# Mobile barn station

A Raspberry Pi 4B with a Sense HAT, mounted on the rover. It reads the nearby
air and its own tilt, then posts a report to the laptop every 5 seconds, as
defined in the [API contract](../docs/API_CONTRACT.md). It works independently
of the rover's Raspberry Pi.

## Install

On Raspberry Pi OS, with the Sense HAT fitted while the power is off:

```sh
sudo apt update
sudo apt install sense-hat
sudo reboot
```

The station uses the system `python3` and needs no other packages. A virtual
environment must be created with `--system-site-packages` to find the Sense HAT
library. Join the same network as the laptop.

## Check the sensors

From the repository root, run `python3 barn/sensors.py`. It prints readings
every 2 seconds without using the network. Tilt the board to check roll and
pitch. Press Ctrl+C to stop.

## Configure and run

Set the laptop address and the same `LMS_BARN_TOKEN` value that the laptop uses.
The prompt below keeps the token out of the shell history.

```bash
export LMS_LAPTOP_URL=http://192.168.50.2:5000
read -rsp "Barn token: " LMS_BARN_TOKEN && export LMS_BARN_TOKEN
python3 barn/station.py
```

Use the laptop's IP address. Flask must listen on the network, and the laptop
firewall must allow the port. Stop the station with Ctrl+C or SIGTERM.

| Centre LEDs | Meaning |
| --- | --- |
| Blue | Starting |
| Green | Laptop accepted the report with every reading |
| Amber | Laptop accepted the report, but some readings are missing |
| Red | Report failed or was rejected. The terminal shows the reason |
| Off | Stopped, or the Sense HAT is unavailable |

## Readings

| Field | Source |
| --- | --- |
| `temperature_c`, `humidity_pct` | Sense HAT humidity sensor |
| `pressure_hpa` | Sense HAT pressure sensor |
| `roll_deg`, `pitch_deg` | Direction of gravity from the accelerometer |

- A failed or out-of-range reading is sent as `null`. A failed report is
  dropped, and the next one uses fresh readings.
- Heat from the processor can raise the temperature and lower the relative
  humidity. No correction is applied, because none has been measured.
  `sensors.py` also prints the processor temperature. Compare the readings with
  a separate thermometer near the station before relying on them.
- Roll and pitch are relative to the Sense HAT board, not the rover. They are
  `null` while the chassis accelerates strongly.
- The code reads the library's internal validity flags, because its public
  methods return 0 or an old value after a failed read. It was written against
  the source of sense-hat 2.6. Run the tests and check the sensors after an update.

## Test without hardware

```sh
python -m unittest discover -s barn -v
```

## References

- [Raspberry Pi Sense HAT documentation](https://www.raspberrypi.com/documentation/accessories/sense-hat.html)
- [Sense HAT API](https://sense-hat.readthedocs.io/en/latest/api/) and
  [library source](https://github.com/astro-pi/python-sense-hat)
- [RTIMULib](https://github.com/RPi-Distro/RTIMULib) driver source for validity
  flags and axis directions
- Python [urllib.request](https://docs.python.org/3/library/urllib.request.html)
  and [signal](https://docs.python.org/3/library/signal.html)
