# Rover

Software for the rover's Raspberry Pi 4B.

- `motors.py` drives the BrickPi3 motors and reads the ultrasonic sensor.
- `safety.py` decides whether the rover may move and runs the stop watchdog.
- `vision.py` finds cows in camera images. It never moves the rover.
- `following.py` chooses one cow and calculates wheel speeds. It never moves the rover.

## Cattle detection

`vision.py` uses Picamera2 and the COCO-pretrained YOLO11n detector, exported to
NCNN at 320 × 320 pixels. It always processes the newest image. A result is
discarded once its image is more than 0.5 s old, or when the camera or detector
fails.

### Model source and licence

| Item | Value |
| --- | --- |
| Weights | [yolo11n.pt, Ultralytics assets v8.3.0](https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt) |
| SHA-256 | `0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1` |
| Exported with | ultralytics 8.4.250, pnnx 20261020 |
| Licence | [AGPL-3.0](https://github.com/ultralytics/ultralytics/blob/main/LICENSE) or a paid Ultralytics Enterprise licence |

Ultralytics states that the AGPL-3.0 route means
[open-sourcing the entire project under AGPL-3.0](https://docs.ultralytics.com/models/yolo11/).
This repository has no licence yet, so both owners must settle this before
distributing the rover with this model. The repository contains neither the
weights nor Ultralytics code.

### Export the model

Do this on a laptop, in a separate virtual environment from the repository root:

```sh
pip install ultralytics==8.4.250 ncnn pnnx==20261020
mkdir -p rover/weights
cd rover/weights
curl -LO https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt
sha256sum yolo11n.pt
yolo export model=yolo11n.pt format=ncnn imgsz=320
```

Check that the SHA-256 value matches the table before exporting. Then copy
`rover/weights/yolo11n_ncnn_model` to the same path on the rover. Git ignores
`weights/`.

### Install and measure on the rover

Use 64-bit Raspberry Pi OS. Picamera2 comes from its package manager:

```sh
sudo apt install python3-picamera2
python3 -m venv --system-site-packages rover/.venv
rover/.venv/bin/pip install "ncnn~=1.0"
rover/.venv/bin/python rover/vision.py
```

The last command prints the detection rate and the delay from image capture to
result. It does not use the motors. Press Ctrl+C to stop.

### Evaluation

These figures come from a laptop, using the exported model and photos from the
COCO 2017 validation set, with a confidence limit of 0.4.

| Check | Result |
| --- | --- |
| Cows covering at least 5% of the image, in 40 photos | 41 of 54 found |
| Photos of horses, sheep, dogs or bears with a false cow | 2 of 40 |

**Speed and accuracy have not been measured on the Raspberry Pi or with the
rover camera.** False cows do occur, so a detection alone is never a reason to move.

## Following a cow

There is no command or program that starts following yet. `RoverControl` in
`safety.py` provides `follow()` for the network service that will call it:

```python
vision = Vision(CowDetector())
vision.start()
control = RoverControl(
    BrickPiHardware(), latch_path, min_clearance_cm, observe=vision.observation
)
control.start()
```

Following starts only on an explicit command, with exactly one cow clearly
nearest the image centre. The operator must renew it within 500 ms, like any
movement. It ends, and the motors stop, when:

- the cow is missing from one processed image, is unclear or leaves the centre
- the camera or detector fails, or the last result is more than 0.5 s old
- the ultrasonic reading is missing, stale or below the clearance limit
- the operator stops or does not renew, or the motors report a fault

It never starts again by itself or switches to another cow. A new command is
required after every stop. An emergency stop stays latched until reset.

### Settings

| Setting | Initial value | Meaning |
| --- | --- | --- |
| `min_clearance_cm` | None | Measured stopping clearance. Nothing moves without it |
| `max_follow_steer` | 0 | Steering while following. At 0 the rover only drives straight |
| `MAX_SPEED` | 0.5 | Highest following speed, as part of the 30% motor power limit |
| `STOP_SIZE` | 0.6 | The rover waits when the cow fills this part of the image |
| `MAX_OFFSET` | 0.4 | Allowed distance from the image centre, as part of half the width |

The ultrasonic sensor only sees ahead. Reverse and turns on the spot are
rejected, and curves stay off until their clearance has been tested.
**None of these values has been tested on the rover.**

### Before any ground test

1. Run `python3 rover/motors.py` with the motors unpowered. Check the port,
   direction and distance readings.
2. Raise the wheels and keep a power cut within reach. Check that each wheel
   turns the right way.
3. With the wheels raised, cover the camera, block the sensor, hide the target
   and stop renewing. The motors must stop every time and stay stopped.
4. On clear ground, measure the stopping distance at the highest speed in use.
   Set `min_clearance_cm` above it with a margin.
5. Use a printed cow picture or model first. Keep people and animals out of the
   path. Do not test near live animals until the chassis has passed these steps.

## Test without hardware

The tests need NumPy, but no camera, BrickPi3 or model. `safety.py` itself does
not use NumPy:

```sh
python -m unittest discover -s rover -v
```

## References

- [Picamera2](https://github.com/raspberrypi/picamera2), capture requests and timeouts
- [Ultralytics YOLO11](https://docs.ultralytics.com/models/yolo11/) and
  [NCNN export](https://docs.ultralytics.com/integrations/ncnn/)
- [NCNN](https://github.com/Tencent/ncnn) Python bindings and YOLO example
- [COCO dataset](https://cocodataset.org/), class list and evaluation photos
