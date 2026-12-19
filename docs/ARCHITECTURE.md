# Livestock Monitoring System architecture

The laptop is the single point of contact for the dashboard and all three
hardware clients. Each device joins a dedicated local Wi-Fi network with
2.4 GHz support. The [API contract](API_CONTRACT.md) defines the messages,
timeouts and failure responses. This document describes the intended design.

## Four devices

| Device | Local work | Network role |
| --- | --- | --- |
| Laptop | One Flask application serves the HTML, CSS and JavaScript dashboard, validates data, manages SQLite, runs analytics and the disease checker, and forwards commands. A separate Python simulator can run on the same laptop. | Receives telemetry at `LMS_LAPTOP_URL`. The local dashboard polls Flask. Only Flask contacts the physical rover at `LMS_ROVER_URL`. |
| ESP8266 smart band | USB-powered Arduino Core firmware built with PlatformIO reads a MAX30102 or available MAX30100, an MPU6050 and a DS18B20 contact probe. An OLED is optional. | Posts one animal's pulse, oxygen saturation, contact temperature, activity and signal quality. |
| Rover Raspberry Pi 4B | Python on Raspberry Pi OS handles Picamera2 capture, target selection, tracking, differential drive, local safety and emergency stop. A compatible BrickPi drives two EV3 motors and reads an EV3 ultrasonic sensor. | Posts status. Accepts commands and serves a recent JPEG to the laptop. |
| Barn Raspberry Pi 4B | Python on Raspberry Pi OS reads temperature, humidity, pressure and orientation from a Sense HAT and shows basic LED status. | Posts environmental readings independently of the rover Pi. |

Both Pis ride on the same chassis. The barn readings describe the air near
the rover as it moves. Neither Pi needs a link to the other.

## Readings and alerts

1. Each producer samples sensors locally. Send the latest valid measurements
   at the reporting interval. Send `null` for unavailable measurements.
2. Flask checks the token, identity, source and payload. The laptop assigns
   UTC receipt time. In a short SQLite transaction, update `devices` and append
   the reading to `band_readings` or `barn_readings`. Index histories by device
   and receipt time. Keep the latest rover state in memory.
3. Acknowledge only after the required writes succeed. A missing acknowledgement
   leaves delivery uncertain. Skip backfill so an old sample cannot appear fresh.
4. The dashboard polls for device state, readings and alerts. Keep last-known
   values visibly dated when a device goes offline. A failed poll indicates
   a dashboard connection problem. It does not establish a sensor fault.

Compute rolling animal baselines separately for each source and animal.
Exclude missing values and poor pulse signals from the corresponding baselines.
Use persistence and cooldown rules for anomalies. Store new and resolved
events in `alerts`. Treat offline devices and invalid measurements separately.

Calculate the temperature-humidity index on the laptop only when both inputs
exist. For air temperature `T` in °C and relative humidity `RH` in percent,
use `THI = (1.8T + 32) - (0.55 - 0.0055RH)(1.8T - 26)`. Thresholds are
configurable demonstration settings. Contact readings are experimental.
The cattle symptom checker ranks possibilities from a sourced JSON knowledge
base using a Naive Bayes approach. It provides no clinical diagnosis.

## Rover control and safety

The operator sends a command through Flask. The rover Pi decides whether it
can move and checks safety before every motor update. Keep the local stop
watchdog independent of image processing, HTTP handling and status reporting.
A blocked camera read or a missing laptop response must never sustain motion.

For following, evaluate OpenCV and the COCO-pretrained Ultralytics YOLO11n
detector on the Pi 4B. A 320-pixel NCNN export is a candidate to measure.
Use a simple proportional controller to steer toward the selected target and
maintain spacing. A track is temporary and conveys no animal identity.
Check model licensing, board revision, drivers and the motor power arrangement
before deployment. No trained weights or hardware performance claims are included.

Start stationary. A timeout, unsafe or missing obstacle reading, lost target
during follow, or control failure stops the motors locally. Emergency stop
stays latched until a deliberate reset. Reset and reconnection never start
movement. See the [command rules](API_CONTRACT.md#rover-control) for transitions.

First test with the wheels raised, supervised, with motor power easy to cut.
Verify startup, loss of control, invalid sonar, target loss, emergency stop and
reset before ground tests. Measure braking distance and sensor coverage in a
clear area before choosing speed and clearance limits. Keep people and animals
out of the test path. The network stop button cannot replace a local power cut.

## Simulator and network boundary

The standard-library simulator sends repeatable, seeded scenarios to the same
telemetry routes. Cover normal and abnormal readings, missing data, heat stress,
disconnects and mock rover status and preview. Keep simulation labels visible
through queries, charts and alerts. Never use simulated state to drive hardware.

Use the root [environment template](../.env.example) for local addresses and
secrets. Limit the laptop's network-facing routes to telemetry and health.
Keep dashboard access on the laptop and limit the rover's listener to the
laptop. Plain HTTP exposes tokens and data to anyone able to observe traffic.
Use only an isolated, trusted demonstration network. Require protected
transport before using a shared or untrusted network.

See the [technical references](../README.md#technical-references) for the
hardware, transport and library documentation behind this design.
