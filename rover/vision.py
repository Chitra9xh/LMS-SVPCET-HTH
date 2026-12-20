"""Cattle detection from the Raspberry Pi camera. This module never moves the rover.

Measure detection speed on the rover with: python3 rover/vision.py
"""

import logging
import sys
import threading
import time
from pathlib import Path
from statistics import median
from typing import NamedTuple

import numpy as np

log = logging.getLogger(__name__)

MODEL_DIR = Path(__file__).parent / "weights" / "yolo11n_ncnn_model"
INPUT_SIZE = 320
COCO_CLASSES = 80
COW = 19
# Starting points. Tune them with images from the rover.
MIN_CONFIDENCE = 0.4
MAX_OVERLAP = 0.5

FRAME_SIZE = (640, 480)
CAMERA_TIMEOUT_S = 1.0
CAMERA_RETRY_S = 2.0
# Counted from image capture, so it includes the detection time.
MAX_OBSERVATION_AGE_S = 0.5


class Detection(NamedTuple):
    """One cow, as a box in image pixels."""

    left: float
    top: float
    right: float
    bottom: float
    confidence: float


class Observation(NamedTuple):
    """The result for one image. No detections means that no cow was found."""

    captured_at: float  # time.monotonic() seconds
    finished_at: float
    width: int
    height: int
    detections: tuple


class PiCamera:
    """Raspberry Pi camera images in OpenCV's BGR order."""

    def __init__(self):
        from picamera2 import Picamera2  # Installed only on the Raspberry Pi.

        self._camera = Picamera2()
        try:
            # Picamera2 names formats in reverse, so RGB888 gives BGR arrays.
            self._camera.configure(
                self._camera.create_video_configuration(
                    main={"size": FRAME_SIZE, "format": "RGB888"}
                )
            )
            self._camera.start()
        except Exception:
            self._camera.close()
            raise

    def read(self):
        """Return the capture time and image. Raise if the camera stalls."""
        request = self._camera.capture_request(wait=CAMERA_TIMEOUT_S)
        try:
            captured_at = request.get_metadata()["SensorTimestamp"] / 1e9
            return min(captured_at, time.monotonic()), request.make_array("main")
        finally:
            request.release()

    def close(self):
        self._camera.close()


class CowDetector:
    """COCO-pretrained YOLO11n exported to NCNN."""

    def __init__(self, model_dir=MODEL_DIR):
        import ncnn

        self._ncnn = ncnn
        self._net = ncnn.Net()
        self._net.opt.num_threads = 3  # Leave a core for the motor watchdog.
        model_dir = Path(model_dir)
        if self._net.load_param(str(model_dir / "model.ncnn.param")) or (
            self._net.load_model(str(model_dir / "model.ncnn.bin"))
        ):
            raise RuntimeError(f"Detection model could not be loaded from {model_dir}")

    def detect(self, image):
        """Return the cows found in a BGR image."""
        height, width = image.shape[:2]
        scale = INPUT_SIZE / max(height, width)
        new_width, new_height = round(width * scale), round(height * scale)
        left, top = (INPUT_SIZE - new_width) // 2, (INPUT_SIZE - new_height) // 2

        mat = self._ncnn.Mat.from_pixels_resize(
            np.ascontiguousarray(image),
            self._ncnn.Mat.PixelType.PIXEL_BGR2RGB,
            width, height, new_width, new_height,
        )
        mat = self._ncnn.copy_make_border(
            mat,
            top, INPUT_SIZE - new_height - top, left, INPUT_SIZE - new_width - left,
            self._ncnn.BorderType.BORDER_CONSTANT, 114.0,
        )
        mat.substract_mean_normalize([], [1 / 255] * 3)  # Spelled this way in NCNN.
        extractor = self._net.create_extractor()
        extractor.input("in0", mat)
        failed, output = extractor.extract("out0")  # Other threads run meanwhile.
        if failed:
            raise RuntimeError("Detection failed")
        return find_cows(np.array(output), scale, left, top, width, height)


def find_cows(output, scale, left, top, width, height):
    """Convert model output to image boxes, keeping one box for each cow.

    Output columns are candidates. Rows are box centre x and y, width, height
    and the class scores, in pixels of the padded model input.
    """
    if output.ndim != 2 or output.shape[0] != 4 + COCO_CLASSES:
        raise RuntimeError(f"Unexpected detection output shape {output.shape}")
    scores = output[4:]
    confidence = scores[COW]
    keep = (confidence >= MIN_CONFIDENCE) & (scores.argmax(axis=0) == COW)
    keep &= np.isfinite(output).all(axis=0)
    x, y, w, h = output[:4, keep]
    boxes = np.stack(
        (
            ((x - w / 2 - left) / scale).clip(0, width),
            ((y - h / 2 - top) / scale).clip(0, height),
            ((x + w / 2 - left) / scale).clip(0, width),
            ((y + h / 2 - top) / scale).clip(0, height),
            confidence[keep],
        ),
        axis=1,
    )
    found = []
    for box in boxes[boxes[:, 4].argsort()[::-1]].tolist():
        cow = Detection(*box)
        if cow.right > cow.left and cow.bottom > cow.top and all(
            overlap(cow, other) <= MAX_OVERLAP for other in found
        ):
            found.append(cow)
    return tuple(found)


def overlap(a, b):
    """Return the intersection of two boxes divided by their union."""
    width = min(a.right, b.right) - max(a.left, b.left)
    height = min(a.bottom, b.bottom) - max(a.top, b.top)
    if width <= 0 or height <= 0:
        return 0.0
    shared = width * height
    areas = sum((c.right - c.left) * (c.bottom - c.top) for c in (a, b))
    return shared / (areas - shared)


class Vision:
    """Detect cows in the newest image, in the background.

    One thread reads the camera and keeps only the latest image. Another runs
    the detector. A slow detector therefore skips images and never falls behind.
    """

    def __init__(self, detector, open_camera=PiCamera, clock=time.monotonic):
        self._detector = detector
        self._open_camera = open_camera
        self._clock = clock
        self._changed = threading.Condition()
        self._closing = threading.Event()
        self._image = None
        self._observation = None
        self._threads = [
            threading.Thread(target=run, name=f"vision-{name}", daemon=True)
            for name, run in (("camera", self._capture), ("detector", self._detect))
        ]

    def start(self):
        for thread in self._threads:
            thread.start()

    def close(self):
        self._closing.set()
        with self._changed:
            self._observation = None
            self._changed.notify_all()
        for thread in self._threads:
            if thread.is_alive():
                thread.join(CAMERA_TIMEOUT_S + 1)

    def observation(self):
        """Return the latest result, or None if it is missing or too old."""
        with self._changed:
            latest = self._observation
        if latest is None:
            return None
        age = self._clock() - latest.captured_at
        return latest if 0 <= age <= MAX_OBSERVATION_AGE_S else None

    def _capture(self):
        while not self._closing.is_set():
            camera = None
            try:
                camera = self._open_camera()
                while not self._closing.is_set():
                    image = camera.read()
                    with self._changed:
                        self._image = image
                        self._changed.notify_all()
            except Exception as problem:
                log.warning("Camera unavailable: %s", problem or type(problem).__name__)
            with self._changed:
                self._image = self._observation = None
            if camera is not None:
                try:
                    camera.close()
                except Exception as problem:
                    log.warning("Camera close failed: %s", problem)
            self._closing.wait(CAMERA_RETRY_S)

    def _detect(self):
        previous = None
        while not self._closing.is_set():
            with self._changed:
                self._changed.wait_for(
                    lambda: self._closing.is_set()
                    or self._image is not None and self._image is not previous
                )
                if self._closing.is_set():
                    return
                previous = self._image
            captured_at, pixels = previous
            try:
                cows = self._detector.detect(pixels)
            except Exception:
                log.exception("Detection failed")
                result = None
            else:
                height, width = pixels.shape[:2]
                result = Observation(captured_at, self._clock(), width, height, cows)
            with self._changed:
                # The camera may have failed while this image was processed.
                if self._image is not None and not self._closing.is_set():
                    self._observation = result


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    vision = Vision(CowDetector(*sys.argv[1:2]))
    vision.start()
    try:
        while True:
            results = {}
            until = time.monotonic() + 5
            while time.monotonic() < until:
                latest = vision.observation()
                if latest:
                    results[latest.captured_at] = latest
                time.sleep(0.01)
            if not results:
                print("No fresh detections")
                continue
            delays = [(r.finished_at - r.captured_at) * 1000 for r in results.values()]
            print(
                f"{len(results) / 5:.1f} images/s, "
                f"capture to result {median(delays):.0f} ms median, "
                f"{max(delays):.0f} ms maximum, cows {list(results.values())[-1].detections}"
            )
    except KeyboardInterrupt:
        pass
    finally:
        vision.close()


if __name__ == "__main__":
    main()
