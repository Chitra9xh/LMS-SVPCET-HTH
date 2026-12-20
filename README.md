# Livestock Monitoring System (LMS)

LMS is a prototype for the **Hack the Hardware** hackathon. The goal is to
bring livestock readings, nearby environmental conditions and rover controls
together on a laptop dashboard. The [virtual simulator](#run-the-virtual-simulator)
can supply readings without physical devices.

Start with the [four-device architecture](docs/ARCHITECTURE.md) and the
[HTTP API contract](docs/API_CONTRACT.md). The contract covers telemetry,
dashboard queries, rover commands and failure handling. The Flask backend
accepts band, barn and rover reports. It stores sensor and alert history in SQLite
and keeps the latest rover status in memory.

## Local configuration

1. Run `cp .env.example .env` from the repository root on a fresh checkout.
2. Fill in only the settings needed on that machine. Use local Wi-Fi addresses
   for the laptop and rover. Keep credentials out of source files and Git.
3. Export the relevant variables in the process environment when running a
   component. The template documents names only. Nothing loads `.env` automatically.

Use a separate Python virtual environment for each Python component. Keep
dependencies with the component that uses them and check hardware compatibility
before pinning versions. Use PlatformIO for the ESP8266 firmware.

## Run the telemetry backend

From the repository root in Bash, use Python 3.12 and a writable working
directory. These commands enable simulated telemetry for this shell session.

```bash
python3 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt
export LMS_SIMULATOR_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python -m flask --app backend.app run --host 127.0.0.1 --port 5000
```

In another terminal, run `curl http://127.0.0.1:5000/api/health`. Expect
`{"status":"ok"}`. Run `python -m unittest discover -s backend/tests -v`
in the activated environment to test with temporary databases and sample
reports. No hardware is required.

- Send a [telemetry example](docs/API_CONTRACT.md#telemetry) to the matching
  POST path with `Content-Type: application/json` and `Authorization: LMS <token>`.
  The barn example uses the simulator credential. For hardware, export a
  distinct token under each role's name from [.env.example](.env.example).
  Blank tokens disable that role. Share each token privately with its sender.
- For device testing on the dedicated Wi-Fi network, export `LMS_LAPTOP_URL`
  with the laptop's LAN origin, for example `http://192.168.50.2:5000`, and
  use `--host 0.0.0.0` on the isolated test laptop. Keep debug mode off.
  Only health and authenticated telemetry are available over the LAN.
  Query devices, latest readings, [history](docs/API_CONTRACT.md#get-apireadingshistory)
  alerts and rover status on the laptop via `127.0.0.1`.
- Run one Flask process. It creates `LMS_DB_PATH` (default `livestock.sqlite3`)
  at startup. A restart preserves devices and readings, clears rover status
  and marks all devices offline until they report again.
- Set `LMS_SIMULATOR_INTERVAL_S` to the same positive interval on both ends
  (default 2 seconds). A device goes offline after three missed intervals.

## Open the dashboard

With Flask running, open [http://127.0.0.1:5000/](http://127.0.0.1:5000/)
on the laptop. Flask serves the page, CSS and JavaScript locally. No frontend
build, internet connection or device token is needed in the browser.

The dashboard follows the laptop's light or dark appearance by default.
Use the moon or sun button in the header to switch modes. The browser
remembers your choice across visits when local storage is available.

- **Overview** lists devices after their first accepted report. Filter the
  registry by hardware or simulation. The page checks health, devices and
  latest readings every two seconds, skipping polls while a request is pending.
  If a refresh fails, connectivity is unknown and previous data may be stale.
- **Livestock** and **Environment** let you select a device, measurement and
  time window from 5 minutes to 24 hours. The chart shows up to the newest
  500 reports in chronological order. Missing measurements break the line.
  Point at the chart or focus it and use the arrow keys to inspect samples.
  The browser displays UTC receipt times in local time.
- **Rover** shows the selected device's latest status. Offline reports are
  historical. Camera readiness comes from the report and does not supply a
  video feed. Camera forwarding and commands are unavailable for both sources.
  **The dashboard cannot move or stop a rover, even in an emergency.**
- **Alerts** shows active or resolved events, device and animal IDs, sources,
  timestamps and barn conditions. Filter by device to narrow the latest 100
  matches. The navigation badge counts active alerts across devices (100+
  at the API limit). A failed refresh marks the previous results as stale.

The test command above covers dashboard access, local assets, disabled
controls, alert handling and simulator compatibility with Flask.

## Review experimental alerts

Run Flask and the [simulator](#run-the-virtual-simulator) with the same interval.
Try `python simulator/simulate.py --scenario high-temperature --duration 60`,
then run the normal scenario with the same seed to see recovery. Start with
stable readings. A condition present throughout warm-up can become the baseline.
These short demonstration settings have no clinical validation.

| Rule | Default |
| --- | --- |
| Contact temperature | Rise of at least 1.5 °C above the probe's baseline. Check fit and surroundings before interpreting it. |
| Heart rate | Change of at least 20 bpm in either direction. Only good pulse signals count. |
| Activity | At most half or at least twice the usual level, with a minimum change of 0.02 g to avoid tiny changes at rest. Zero is valid. |
| Barn heat risk | Mild at THI 72, moderate at 79, severe at 89. An active warning clears below 70. |

Configure `HealthConfig` and `HeatThresholds` in [anomaly.py](backend/anomaly.py).
Each source, band, animal and measurement has a separate history. After ten
valid samples, compare a five-sample median to up to 31 ordinary samples.
The current reading and median must agree for three consecutive decisions
to signal a change or recovery. Abnormal samples stay out of the baseline.
With two fresh peers from the same source, temperature and pulse changes
must differ from the median peer change by at least half the individual
threshold in the same direction. Shared shifts are inconclusive.

Flask evaluates each new reading in the same transaction as its alerts.
Open health alerts retain their reference samples across restarts. Other
baselines warm up again. A resolved health rule waits 30 seconds before it
can reopen for the same identity (`HEALTH_COOLDOWN_S` in the store).
Heat and connectivity use their own thresholds and can recur immediately.
Missing data cannot resolve a measurement alert. THI needs air temperature
and relative humidity from the same report. Even a normal simulated barn
may cross a heat threshold.

The dashboard polls [GET /api/alerts](docs/API_CONTRACT.md#get-apialerts)
every two seconds. Each request checks all registered devices, even when
every sender is silent. Detection requires a running server and a poll
during the outage. A fresh accepted report, including a null-only report,
clears that device's offline alert. After restart, registered devices stay
offline until they report again.

## Run the virtual simulator

Use the activated Bash shell from the backend setup. Stop the foreground
Flask process with Ctrl+C first. Running both processes in the same shell
lets them inherit the same temporary `LMS_SIMULATOR_TOKEN`. Keep the token
out of command arguments and Git. The simulator uses only the Python
standard library and posts to `LMS_LAPTOP_URL` (default `http://127.0.0.1:5000`).

```bash
export LMS_SIMULATOR_INTERVAL_S=2
python -m flask --app backend.app run --host 127.0.0.1 --port 5000 &
lms_pid=$!
# Once Flask is listening, choose one run at a time.
python simulator/simulate.py --animals 3 --stations 1 --seed 42 --rover --duration 60
python simulator/simulate.py --scenario high-temperature --interval 2 --duration 90
python simulator/simulate.py --scenario reconnect --duration 60
# Stop the background Flask process after the last run.
kill "$lms_pid"
```

Open the dashboard and filter by **Simulation**. The defaults are three
animals, one station, seed 42, `normal` and no rover. Both counts allow
1–99. Omit `--duration` to run until Ctrl+C. Set the same interval in
seconds for Flask and the simulator. `--interval` overrides the simulator's
environment setting only. Run `python simulator/simulate.py --help` for options.

Each device has a repeatable sequence. The laptop assigns actual receipt
times. Interrupted deliveries are discarded without replay. Synthetic values
are demonstration assumptions and have no veterinary validation.

Band and barn scenarios start with ten normal reports. Numeric changes
build over the next six reports and persist. Only the first device of each
affected type changes, so other devices can serve as comparisons.

| `--scenario` | Behaviour |
| --- | --- |
| `normal` | Gradual variation around each device's baseline. |
| `high-temperature` | Raise contact temperature by 2.5 °C. |
| `high-heart-rate` | Raise heart rate by 35 bpm. |
| `low-activity` / `high-activity` | Scale activity to 10% or 350% of its normal value. |
| `heat-stress` | Raise barn temperature by 13 °C and humidity by 22 percentage points. |
| `missing` | Send null measurements from the first band and barn. Both stay online. |
| `poor-signal` | Mark pulse quality poor and send null heart rate and SpO₂. |
| `disconnect` | Stop sending from `sim-band-01` for the rest of the run. |
| `reconnect` | Skip six reports from that band, then resume with a fresh sample. Flask marks it offline after three intervals. |
| `rover-emergency` | With `--rover`, hold emergency stop after the mock drive. |

`--rover` adds read-only `sim-rover-01` telemetry. Three idle reports and
four manual reports precede a stationary operator or emergency stop.
The [labelled JPEG test card](simulator/mock-rover.jpg) is a static fixture.
There is no live preview, so the simulator keeps `camera_ready` false,
omits follow mode and always sends a null `control_id`. It sends no commands.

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

The backend uses these official examples and guides for implementation details.

- Flask [application factories](https://flask.palletsprojects.com/en/stable/patterns/appfactories/),
  [error handlers](https://flask.palletsprojects.com/en/stable/errorhandling/)
  and [test client](https://flask.palletsprojects.com/en/stable/testing/) for
  startup, JSON errors and request tests.
- Python [JSON decoder hooks](https://docs.python.org/3/library/json.html),
  [UTC datetimes](https://docs.python.org/3/library/datetime.html) and
  [secrets](https://docs.python.org/3/library/secrets.html) for duplicate
  keys, receipt timestamps, token generation and comparison.
- Python [sqlite3 placeholders, Row and connection context manager](https://docs.python.org/3/library/sqlite3.html),
  SQLite [UPSERT](https://www.sqlite.org/lang_upsert.html) and
  [transactions](https://www.sqlite.org/lang_transaction.html) for atomic
  registration and storage. One connection serializes access, so the backend
  keeps the default journal mode after evaluating [WAL](https://www.sqlite.org/wal.html).
- Python [unittest](https://docs.python.org/3/library/unittest.html) and
  [TemporaryDirectory](https://docs.python.org/3/library/tempfile.html#tempfile.TemporaryDirectory)
  for isolated tests. The example payloads use illustrative data.

Dashboard implementation references

- Flask [file serving](https://flask.palletsprojects.com/en/stable/api/#flask.send_from_directory)
  and [test client](https://flask.palletsprojects.com/en/stable/testing/), plus
  Python [HTMLParser](https://docs.python.org/3/library/html.parser.html) for
  checking the initial markup.
- MDN [Fetch](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch),
  [timeouts](https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/timeout_static),
  [intervals](https://developer.mozilla.org/en-US/docs/Web/API/Window/setInterval)
  and [URLSearchParams](https://developer.mozilla.org/en-US/docs/Web/API/URLSearchParams)
  for polling and bounded queries.
- MDN [CSS Grid](https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Grid_layout/Basic_concepts),
  [textContent](https://developer.mozilla.org/en-US/docs/Web/API/Node/textContent),
  [fieldsets](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/fieldset)
  and [disabled controls](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Attributes/disabled)
  for responsive panels and read-only rover controls.
- MDN [color-scheme](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Properties/color-scheme),
  [matchMedia](https://developer.mozilla.org/en-US/docs/Web/API/Window/matchMedia),
  [localStorage](https://developer.mozilla.org/en-US/docs/Web/API/Window/localStorage)
  and [aria-pressed](https://developer.mozilla.org/en-US/docs/Web/Accessibility/ARIA/Reference/Attributes/aria-pressed)
  for system appearance, the saved theme and the toggle's accessible state.
- MDN [createElementNS](https://developer.mozilla.org/en-US/docs/Web/API/Document/createElementNS),
  [SVG paths](https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Element/path)
  and [ResizeObserver](https://developer.mozilla.org/en-US/docs/Web/API/ResizeObserver)
  for responsive charts. After reviewing the [Chart.js line chart example](https://www.chartjs.org/docs/latest/charts/line.html),
  we used native SVG to keep single-series charts offline without a library.

Simulator implementation references

- Python [seeded generators](https://docs.python.org/3/library/random.html),
  [argument parsing](https://docs.python.org/3/library/argparse.html) and
  [monotonic timing](https://docs.python.org/3/library/time.html) for repeatable
  device sequences, scenario options and scheduling.
- Python [JSON encoding](https://docs.python.org/3/library/json.html),
  [URL parsing](https://docs.python.org/3/library/urllib.parse.html),
  [requests and redirect handlers](https://docs.python.org/3/library/urllib.request.html)
  and [HTTP errors](https://docs.python.org/3/library/urllib.error.html)
  for authenticated reports with redirects disabled.

Alert implementation references

- Python [median](https://docs.python.org/3/library/statistics.html#statistics.median),
  [bounded deques](https://docs.python.org/3/library/collections.html#collections.deque),
  [ISO timestamps](https://docs.python.org/3/library/datetime.html#datetime.datetime.fromisoformat)
  and [SQLite unique partial indexes](https://sqlite.org/partialindex.html)
  for filtering, restart handling and one active event per identity and rule.
- [Surface temperature limitations](https://www.frontiersin.org/journals/veterinary-science/articles/10.3389/fvets.2023.1162708/full),
  [heart rate during routine activity](https://pubmed.ncbi.nlm.nih.gov/31005321/)
  and [individual activity patterns](https://pubmed.ncbi.nlm.nih.gov/28318584/)
  inform the use of personal baselines. The numeric changes above are prototype settings.
- [DairyNZ THI calculation](https://www.dairynz.co.nz/media/de3pp4xx/technote-21_web.pdf#page=3),
  [MANAGE livestock heat bands](https://www.manage.gov.in/publications/eBooks/Climate%20Resilient%20Animal%20Husbandry.pdf#page=114)
  and [UF/IFAS heat stress guidance](https://ask.ifas.ufl.edu/publication/AN356)
  describe the index and variation in risk thresholds.
