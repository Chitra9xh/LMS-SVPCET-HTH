# Livestock Monitoring System

A **Hack the Hardware** prototype for monitoring cattle, barn conditions and rover status from one laptop. Flask serves the dashboard and stores sensor readings and alerts in SQLite. Use the simulator to try it without hardware.

[Architecture](docs/ARCHITECTURE.md) · [HTTP API](docs/API_CONTRACT.md) · [Configuration](.env.example) · [Smart band](firmware/esp8266-band/README.md) · [Barn station](barn/README.md)

## Run locally

Use Python 3.12, Node.js and npm. From the repository root in Bash, run these commands once.

```bash
python3 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt
```

Activate the environment in each new shell. Start **one** server and open [127.0.0.1:5000](http://127.0.0.1:5000/). Stop with Ctrl+C.

| Command | Purpose |
| --- | --- |
| `npm start` | Develop locally with Flask and debugging disabled. |
| `npm run deploy` | Serve the same app locally with Waitress in one process. |
| `python -m unittest discover -s backend/tests -v` | Run backend, simulator and dashboard tests using temporary databases. |

Both servers bind to loopback. All assets ship locally, so you can skip `npm install` and frontend builds. Check [server health](http://127.0.0.1:5000/api/health) if the dashboard cannot connect.

## Run the virtual simulator

Set the same private `LMS_SIMULATOR_TOKEN` in both terminals **before starting the server**. Generate a token once with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Paste it at the hidden prompt in each Bash shell.

```bash
read -rs -p "Simulator token: " LMS_SIMULATOR_TOKEN && echo
export LMS_SIMULATOR_TOKEN
```

Start `npm run deploy` in the first terminal. In the second, activate the environment and run one example at a time.

```bash
python simulator/simulate.py --animals 3 --stations 1 --seed 42 --rover
python simulator/simulate.py --scenario high-temperature --duration 90
python simulator/simulate.py --scenario reconnect --duration 60
```

Use Ctrl+C to stop an indefinite run. Counts allow 1–99 per type. Match `LMS_SIMULATOR_INTERVAL_S` on both sides (default 2 seconds). Missed reports are discarded.

- **Scenarios** include `normal`, `high-temperature`, `high-heart-rate`, `low-activity`, `high-activity`, `heat-stress`, `missing`, `poor-signal`, `disconnect`, `reconnect` and `rover-emergency` (requires `--rover`).
- Changes affect the first band or station after ten baseline reports. Missing values keep devices online. Disconnection stops reports, and reconnection resumes after six skipped intervals.

## Dashboard

- **Overview** separates hardware from simulation. Use the header toggle to switch between light and dark themes. Polling runs every two seconds. A failed refresh marks previous readings as stale.
- **Herd** filters bands by source, attention or connectivity. Open an animal to inspect its pulse, SpO₂, contact temperature and activity.
- **Barn** shows temperature, humidity, pressure, roll, pitch and the temperature-humidity index (THI). Select a measurement to jump to its chart. Inspect samples with the pointer or arrow keys. History covers up to 500 reports over 5 minutes to 24 hours, with gaps for missing values.
- **Alerts** filters the latest 100 matches by device and state. The active count shows `100+` at the limit. Open a linked identity for details.
- **Rover** shows reported status only. **The dashboard cannot move or stop a rover, including in an emergency.** Camera forwarding is unavailable.

### Experimental alerts

[Detection rules](backend/anomaly.py) compare sustained changes with individual baselines. Defaults flag a contact temperature rise of 1.5 °C, a pulse change of 20 bpm or activity halving or doubling with at least 0.02 g change. THI bands start at 72, 79 and 89. Heat warnings clear below 70. Missing values cannot clear measurement alerts.

These demonstration settings and synthetic readings have no clinical validation. Consult a veterinarian about signs of illness.

## Devices and storage

Export the settings listed in [.env.example](.env.example) in your shell. The application does not load `.env` automatically. Keep secrets out of Git. Blank tokens disable their roles. Give each sender a distinct credential.

- For hardware on isolated Wi-Fi, set `LMS_LAPTOP_URL` to the laptop's LAN origin and run `python -m waitress --listen=0.0.0.0:5000 --call backend.app:create_app` instead of the loopback launcher. Only health and authenticated telemetry are available over the LAN. Keep the dashboard on the laptop.
- `LMS_DB_PATH` defaults to `livestock.sqlite3`. Restarts preserve readings and alerts, clear rover status and mark devices offline until fresh reports arrive. Alert polls detect outages after three missed intervals.

**Ownership** — Chitransh maintains the application, simulator and analytics. Siddhant maintains firmware, barn hardware and robotics. Use an `issue-<number>-<description>` branch and agree on API changes before implementation.

## Technical references

<details>
<summary>Implementation guides, examples and data sources</summary>

- **Launch** — [npm scripts](https://docs.npmjs.com/cli/v11/commands/npm-run/), [Flask with Waitress](https://flask.palletsprojects.com/en/stable/deploying/waitress/)
- **Protocol** — [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110.html), [JSON](https://www.rfc-editor.org/rfc/rfc8259.html), [UTC timestamps](https://www.rfc-editor.org/rfc/rfc3339.html), [cache control](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Cache-Control), [OWASP REST guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html)
- **Flask** — [application factories](https://flask.palletsprojects.com/en/stable/patterns/appfactories/), [Flask JSON requests](https://flask.palletsprojects.com/en/stable/patterns/javascript/), [error handlers](https://flask.palletsprojects.com/en/stable/errorhandling/), [file serving](https://flask.palletsprojects.com/en/stable/api/#flask.send_from_directory), [test client](https://flask.palletsprojects.com/en/stable/testing/)
- **Python** — [JSON hooks and encoding](https://docs.python.org/3/library/json.html), [UTC datetimes](https://docs.python.org/3/library/datetime.html), [secrets](https://docs.python.org/3/library/secrets.html), [unittest](https://docs.python.org/3/library/unittest.html), [TemporaryDirectory](https://docs.python.org/3/library/tempfile.html#tempfile.TemporaryDirectory), [HTMLParser](https://docs.python.org/3/library/html.parser.html)
- **Storage** — [sqlite3 placeholders, Row and transactions](https://docs.python.org/3/library/sqlite3.html), [UPSERT](https://www.sqlite.org/lang_upsert.html), [transactions](https://www.sqlite.org/lang_transaction.html), [SQLite unique partial indexes](https://sqlite.org/partialindex.html), [WAL trade-offs](https://www.sqlite.org/wal.html)
- **Polling and charts** — [Fetch](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch), [timeouts](https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/timeout_static), [intervals](https://developer.mozilla.org/en-US/docs/Web/API/Window/setInterval), [URLSearchParams](https://developer.mozilla.org/en-US/docs/Web/API/URLSearchParams), [createElementNS](https://developer.mozilla.org/en-US/docs/Web/API/Document/createElementNS), [SVG paths](https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Element/path), [ResizeObserver](https://developer.mozilla.org/en-US/docs/Web/API/ResizeObserver)
- **Layout and controls** — [CSS Grid](https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Grid_layout/Basic_concepts), [textContent](https://developer.mozilla.org/en-US/docs/Web/API/Node/textContent), [fieldsets](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/fieldset), [disabled controls](https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Attributes/disabled), [color-scheme](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Properties/color-scheme), [matchMedia](https://developer.mozilla.org/en-US/docs/Web/API/Window/matchMedia), [localStorage](https://developer.mozilla.org/en-US/docs/Web/API/Window/localStorage), [aria-pressed](https://developer.mozilla.org/en-US/docs/Web/Accessibility/ARIA/Reference/Attributes/aria-pressed)
- **Simulation** — [seeded generators](https://docs.python.org/3/library/random.html), [argument parsing](https://docs.python.org/3/library/argparse.html), [monotonic timing](https://docs.python.org/3/library/time.html), [URL parsing](https://docs.python.org/3/library/urllib.parse.html), [requests and redirect handlers](https://docs.python.org/3/library/urllib.request.html), [HTTP errors](https://docs.python.org/3/library/urllib.error.html)
- **Alert processing** — [median](https://docs.python.org/3/library/statistics.html#statistics.median), [bounded deques](https://docs.python.org/3/library/collections.html#collections.deque), [ISO timestamps](https://docs.python.org/3/library/datetime.html#datetime.datetime.fromisoformat)
- **Hardware** — [PlatformIO ESP8266](https://docs.platformio.org/en/latest/platforms/espressif8266.html), [ESP8266 Wi-Fi station](https://arduino-esp8266.readthedocs.io/en/latest/esp8266wifi/station-class.html), [Sense HAT API](https://sense-hat.readthedocs.io/en/latest/api/), [BrickPi3](https://github.com/DexterInd/BrickPi3), [Picamera2](https://www.raspberrypi.com/documentation/accessories/camera-software.html), [robot safety background](https://www.osha.gov/otm/section-4-safety-hazards/chapter-4)
- **Measurement limitations** — [Surface temperature limitations](https://www.frontiersin.org/journals/veterinary-science/articles/10.3389/fvets.2023.1162708/full), [heart rate during routine activity](https://pubmed.ncbi.nlm.nih.gov/31005321/), [individual activity patterns](https://pubmed.ncbi.nlm.nih.gov/28318584/)
- **Barn heat risk** — [DairyNZ THI calculation](https://www.dairynz.co.nz/media/de3pp4xx/technote-21_web.pdf#page=3), [MANAGE livestock heat bands](https://www.manage.gov.in/publications/eBooks/Climate%20Resilient%20Animal%20Husbandry.pdf#page=114), [UF/IFAS heat stress guidance](https://ask.ifas.ufl.edu/publication/AN356)
- **Fonts** — Outfit and Playfair Display, [SIL Open Font License 1.1](dashboard/fonts/OFL.txt)

</details>
