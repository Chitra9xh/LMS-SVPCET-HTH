"""Run from the repository root with: python -m unittest discover -s rover

Needs NumPy, but no camera or detection model.
"""

import logging
import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

import vision
from vision import Detection, Vision, find_cows

logging.disable(logging.CRITICAL)

IMAGE = np.zeros((480, 640, 3), np.uint8)
COW = Detection(100.0, 100.0, 300.0, 250.0, 0.9)


def model_output(*candidates):
    """Build output columns from (x, y, width, height, class index, score)."""
    output = np.zeros((84, len(candidates)), np.float32)
    for column, (x, y, w, h, kind, score) in enumerate(candidates):
        output[:4, column] = x, y, w, h
        output[4 + kind, column] = score
    return output


class FindCowsTest(unittest.TestCase):
    def find(self, *candidates):
        # A 640 x 480 image fills the 320-pixel input with 40 rows of padding.
        return find_cows(model_output(*candidates), 0.5, 0, 40, 640, 480)

    def test_maps_boxes_back_to_the_image(self):
        [cow] = self.find((160, 160, 100, 80, 19, 0.75))
        self.assertEqual(cow, Detection(220, 160, 420, 320, 0.75))

    def test_clips_boxes_to_the_image(self):
        [cow] = self.find((0, 45, 60, 40, 19, 0.75))
        self.assertEqual(cow[:4], (0, 0, 60, 50))

    def test_ignores_other_classes_and_weak_scores(self):
        output = model_output((160, 160, 50, 50, 19, 0.5), (90, 90, 50, 50, 19, 0.39))
        output[4 + 17, 0] = 0.6  # More likely a horse than a cow.
        self.assertEqual(find_cows(output, 0.5, 0, 40, 640, 480), ())

    def test_keeps_the_best_of_overlapping_boxes(self):
        cows = self.find(
            (100, 160, 80, 80, 19, 0.6),
            (102, 161, 80, 80, 19, 0.9),
            (240, 160, 80, 80, 19, 0.7),
        )
        self.assertEqual([round(cow.confidence, 1) for cow in cows], [0.9, 0.7])

    def test_rejects_unusable_output(self):
        self.assertEqual(self.find((float("nan"), 160, 80, 80, 19, 0.9)), ())
        with self.assertRaises(RuntimeError):
            find_cows(np.zeros((5, 2100)), 0.5, 0, 40, 640, 480)


class FakeCamera:
    """Give queued images. A queued exception simulates a camera failure."""

    def __init__(self):
        self.images = queue.Queue()
        self.close = Mock()

    def read(self):
        item = self.images.get(timeout=5)
        if isinstance(item, Exception):
            raise item
        return item


class VisionTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.camera = FakeCamera()
        self.open_camera = Mock(return_value=self.camera)
        self.detector = Mock()
        self.detector.detect.return_value = (COW,)
        patcher = patch.object(vision, "CAMERA_RETRY_S", 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.vision = Vision(self.detector, self.open_camera, clock=lambda: self.now)

    def start(self):
        self.vision.start()
        self.addCleanup(self.vision.close)
        self.addCleanup(self.camera.images.put, RuntimeError("test finished"))

    def wait_for(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), deadline, "Timed out")
            time.sleep(0.001)

    def test_age_counts_from_capture(self):
        self.assertIsNone(self.vision.observation())
        self.start()
        self.camera.images.put((99.8, IMAGE))
        self.wait_for(self.vision.observation)
        result = self.vision.observation()
        self.assertEqual((result.captured_at, result.detections), (99.8, (COW,)))
        self.assertEqual((result.width, result.height), (640, 480))
        self.now = 99.8 + vision.MAX_OBSERVATION_AGE_S + 0.01
        self.assertIsNone(self.vision.observation())

    def test_slow_detector_skips_to_the_newest_image(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def detect(image):
            entered.set()
            release.wait(5)
            return ()

        self.detector.detect.side_effect = detect
        self.start()
        self.camera.images.put((99.6, IMAGE))
        self.assertTrue(entered.wait(5))
        for captured_at in (99.7, 99.8, 99.9):
            self.camera.images.put((captured_at, IMAGE))
        self.wait_for(lambda: self.vision._image[0] == 99.9)
        release.set()
        self.wait_for(
            lambda: (latest := self.vision.observation())
            and latest.captured_at == 99.9
        )
        self.assertEqual(self.detector.detect.call_count, 2)

    def test_camera_failure_clears_the_result_and_reopens(self):
        self.start()
        self.camera.images.put((99.9, IMAGE))
        self.wait_for(self.vision.observation)
        self.open_camera.side_effect = [RuntimeError("unplugged"), self.camera]
        self.camera.images.put(RuntimeError("timed out"))
        self.wait_for(lambda: self.open_camera.call_count == 3)
        self.assertIsNone(self.vision.observation())
        self.camera.close.assert_called_once()
        self.camera.images.put((99.95, IMAGE))
        self.wait_for(self.vision.observation)

    def test_result_finished_after_camera_failure_is_dropped(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.detector.detect.side_effect = lambda image: (
            entered.set(), release.wait(5), ())[2]
        self.start()
        self.camera.images.put((99.9, IMAGE))
        self.assertTrue(entered.wait(5))
        self.camera.images.put(RuntimeError("timed out"))
        self.wait_for(lambda: self.open_camera.call_count == 2)
        release.set()
        time.sleep(0.05)
        self.assertIsNone(self.vision.observation())

    def test_detector_failure_clears_the_result_and_continues(self):
        self.start()
        self.camera.images.put((99.8, IMAGE))
        self.wait_for(self.vision.observation)
        self.detector.detect.side_effect = [RuntimeError("bad output"), ()]
        self.camera.images.put((99.85, IMAGE))
        self.wait_for(lambda: self.vision.observation() is None)
        self.camera.images.put((99.9, IMAGE))
        self.wait_for(self.vision.observation)
        self.assertEqual(self.vision.observation().detections, ())


if __name__ == "__main__":
    unittest.main()
