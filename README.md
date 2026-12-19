# Livestock Monitoring System (LMS)

LMS is a prototype for the **Hack the Hardware** hackathon. The goal is to
bring livestock readings, nearby environmental conditions and rover controls
together on a laptop dashboard. A simulator will support development without
physical devices.

This repository currently contains setup and contribution conventions. There
is no application to run or dependency to install yet.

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

Create each directory with its first implementation, test or document.

| Planned path | Responsibility | Owner |
| --- | --- | --- |
| `backend/` | Flask application, SQLite storage, analytics and disease checker | Chitransh |
| `dashboard/`, `simulator/` | Browser interface and simulated devices | Chitransh |
| `firmware/esp8266-band/` | Smart band firmware and sensors | Siddhant |
| `rover/`, `barn/` | Rover control, safety, vision and mobile environmental station | Siddhant |
| `docs/` | Architecture and interfaces | Chitransh |
| `docs/HARDWARE_SETUP.md` | Hardware setup | Siddhant |
| `tests/` | Component tests and joint integration checks | Both |

Work on a separate `issue-<number>-<short-description>` branch for each issue.
Agree on shared interface changes together before implementation. Coordinate
changes to the other owner's components and request their review before merging.
