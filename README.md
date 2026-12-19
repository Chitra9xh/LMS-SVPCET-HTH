# Livestock Monitoring System (LMS)

LMS is a prototype for the **Hack the Hardware** hackathon. The goal is to
bring livestock readings, nearby environmental conditions and rover controls
together on a laptop dashboard. A simulator will support development without
physical devices.

Start with the [four-device architecture](docs/ARCHITECTURE.md) and the
[HTTP API contract](docs/API_CONTRACT.md). The contract covers telemetry,
dashboard queries, rover commands and failure handling. The repository
currently contains documentation and configuration only.

## Local configuration

1. Run `cp .env.example .env` from the repository root on a fresh checkout.
2. Fill in only the settings needed on that machine. Use local Wi-Fi addresses
   for the laptop and rover. Keep credentials out of source files and Git.
3. Export the relevant variables in the process environment when running a
   component. The template documents names only. Nothing loads `.env` automatically.

Use a separate Python virtual environment for each Python component. Keep
dependencies with the component that uses them and check hardware compatibility
before pinning versions. Use PlatformIO for the ESP8266 firmware.

## Layout and ownership

Create each remaining directory with its first implementation, test or document.

| Planned path | Responsibility | Owner |
| --- | --- | --- |
| `docs/HARDWARE_SETUP.md` | Hardware setup | ADITRI |
| `tests/` | Component tests and joint integration checks | ADITRI |
| `backend/` | Flask application, SQLite storage, analytics and disease checker | Chitransh |
| `dashboard/`, `simulator/` | Browser interface and simulated devices | Chitransh |
| `firmware/esp8266-band/` | Smart band firmware and sensors | Siddhant |
| `rover/`, `barn/` | Rover control, safety, vision and mobile environmental station | Siddhant |
| `docs/` | Architecture and interfaces | Chitransh |


Work on a separate `issue-<number>-<short-description>` branch for each issue.
Agree on shared interface changes together before implementation. Coordinate
changes to the other owner's components and request their review before merging.

## Technical references

| Design area | Documentation used |
| --- | --- |
| HTTP and payloads | [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110.html), [JSON](https://www.rfc-editor.org/rfc/rfc8259.html), [UTC timestamps](https://www.rfc-editor.org/rfc/rfc3339.html), [cache control](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Cache-Control) |
| Laptop | [Flask JSON requests](https://flask.palletsprojects.com/en/stable/patterns/javascript/), [SQLite transactions](https://docs.python.org/3/library/sqlite3.html), [OWASP REST guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html) |
| Band and mobile station | [PlatformIO ESP8266](https://docs.platformio.org/en/latest/platforms/espressif8266.html), [ESP8266 Wi-Fi station](https://arduino-esp8266.readthedocs.io/en/latest/esp8266wifi/station-class.html), [Sense HAT API](https://sense-hat.readthedocs.io/en/latest/api/) |
| Rover | [BrickPi3 hardware support](https://github.com/DexterInd/BrickPi3), [Picamera2](https://www.raspberrypi.com/documentation/accessories/camera-software.html), [monotonic timers](https://docs.python.org/3/library/time.html#time.monotonic), [robot safety background](https://www.osha.gov/otm/section-4-safety-hazards/chapter-4) |
| Planned vision evaluation | [Ultralytics YOLO11 pretrained models](https://docs.ultralytics.com/models/yolo11/), [Raspberry Pi and NCNN](https://docs.ultralytics.com/guides/raspberry-pi/) |

The JSON examples illustrate this project's interface. No third-party code
examples, model weights or datasets are included.
