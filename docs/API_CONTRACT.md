# LMS HTTP API contract

This document specifies the interfaces for the [four-device design](ARCHITECTURE.md).
Devices post to `LMS_LAPTOP_URL`. The laptop dashboard uses the same paths
on its loopback origin. The laptop also calls two paths on the rover, listed
under [Rover control](#rover-control). Coordinate changes with both owners.
See the [technical references](../README.md#technical-references) for protocol details.

## Wire format

- Use UTF-8 JSON objects with `Content-Type: application/json` for POST bodies
  and JSON responses. GET has no body. The only binary success is a JPEG frame.
  Send `Cache-Control: no-store` on responses.
- Use exactly the keys shown for each request. All are required unless marked
  optional. Reject duplicate keys, unknown fields, unknown or repeated query
  parameters, numeric strings in JSON number fields, booleans as numbers and
  non-finite numbers. Query integers are unsigned decimal strings.
- All times use UTC with exactly three fractional digits, for example
  `2026-12-19T12:00:00.123Z` (RFC 3339). The laptop assigns `received_at`
  when the request arrives. Producers omit timestamps. Use a local monotonic
  clock for watchdogs and elapsed intervals.
- All success responses use HTTP 200. All errors, including frame errors, use
  the [error format](#errors). Examples contain illustrative data only.

## Access and identity

Use `Authorization: LMS <token>` for authenticated calls. The token is an
opaque, locally provisioned random string of 32 to 128 ASCII letters, digits,
hyphens or underscores. Use a different value for each credential below.
A blank setting disables that role. Never put secrets in URLs, logs,
source, HTML or browser storage.

| Caller | Allowed operation | Credential on the receiving side |
| --- | --- | --- |
| Physical band, barn or rover | POST to its own telemetry path with its assigned ID | `LMS_BAND_TOKEN`, `LMS_BARN_TOKEN` or `LMS_ROVER_TOKEN` respectively |
| Simulator | POST simulated telemetry on any of the three paths | `LMS_SIMULATOR_TOKEN` |
| Operator on the laptop | POST rover commands | `LMS_ROVER_CONTROL_TOKEN`, supplied by the operator and held only in page memory |
| Laptop to physical rover | POST commands and GET frames | `LMS_ROVER_CONTROL_TOKEN`, set separately by Flask on this hop |

Dashboard reads and disease checks require loopback access without a token. Operator
commands require both loopback and the control token. Restrict browser access
to the dashboard's own origin, validate Host and reject foreign origins.
Health is open on the demonstration LAN. Only configured devices may write
telemetry. The physical rover accepts calls only from the laptop with valid
authentication. Do not follow redirects with credentials.

| Kind | Hardware ID | Simulation ID |
| --- | --- | --- |
| Band | `band-01` | `sim-band-01` through `sim-band-99` |
| Barn | `barn-01` | `sim-barn-01` through `sim-barn-99` |
| Rover | `rover-01` | `sim-rover-01` |

These are the initial assignments. Match the token role, route, `device_id`
and `source` together. The only source strings are `hardware` and `simulation`.
Band `animal_id` values match `^[a-z][a-z0-9-]{0,31}$`. Reserve the `sim-`
prefix for simulations and require it there. Use separate device records,
readings, alert state and baselines for the two sources.

## Timing and disconnection

| Operation | Initial target | Offline or expiry rule |
| --- | --- | --- |
| Physical band report | Every 2 s | Offline at 6 s |
| Physical barn report | Every 5 s | Offline at 15 s |
| Physical rover status | Every 1 s | Offline at 3 s |
| Simulated reports | Configurable, default 2 s | Offline at 3 × configured interval, default 6 s |
| Dashboard state and alerts | Every 2 s | Show stale data and connection warning on polling failure |
| Preview while visible | 2–5 frames/s | Discard frames older than 1 s at the producer |
| Manual and follow renewal | Every 200 ms | Rover stops at 500 ms without a valid renewal |

Mark a device offline when the age of its last accepted report reaches
three reporting intervals. Configure the same simulation interval on both
ends. A device first appears after one accepted report. The next valid report
restores connectivity. Authentication failures, rejected payloads, reads and
commands never refresh `last_seen_at`. A report with all measurements `null`
still confirms connectivity. After laptop restart, mark devices offline until
a fresh report arrives and discard cached rover state.

On connection loss, reconnect to Wi-Fi and send the next fresh sample.
Do not queue old telemetry or replay a POST after an uncertain response.
Keep sampling independent of transmission. In particular, the pulse sensor
needs its own sampling window. Validate all timing targets on hardware.

## Telemetry

### POST /api/telemetry/band

```json
{
  "device_id": "band-01", "animal_id": "cow-01", "source": "hardware",
  "heart_rate_bpm": 72, "spo2_pct": 97, "contact_temp_c": 37.2,
  "activity": 0.04, "signal_quality": "good"
}
```

| Field | Accepted value |
| --- | --- |
| `heart_rate_bpm` | Number greater than zero, beats per minute |
| `spo2_pct` | Number greater than zero and at most 100, percent |
| `contact_temp_c` | Number in degrees Celsius at the probe |
| `activity` | Nonnegative number in g, mean of `abs(sqrt(ax² + ay² + az²) - 1)` over samples since the previous report, axes in g |
| `signal_quality` | Pulse signal classification, `good`, `poor` or `null` if unknown |

If quality is poor or unknown, send both pulse-derived values as `null`.
Reject inconsistent pairs. A good signal can still have an unavailable value.
Zero activity is valid at rest. Do not treat contact temperature as core temperature.

### POST /api/telemetry/barn

```json
{
  "device_id": "sim-barn-01", "source": "simulation",
  "temperature_c": 28.5, "humidity_pct": 64, "pressure_hpa": 1008.2,
  "roll_deg": -2.1, "pitch_deg": null
}
```

| Field | Accepted value |
| --- | --- |
| `temperature_c` | Local air temperature, number in °C |
| `humidity_pct` | Relative humidity, number from 0 to 100 inclusive |
| `pressure_hpa` | Atmospheric pressure, positive number in hPa |
| `roll_deg`, `pitch_deg` | Sense HAT board axes in degrees, normalized to `-180 <= angle < 180` |

For both reports, every measurement key must be present. Each measurement
can be `null` when absent, faulty or out of the sensor's usable range. Reject
invalid non-null values. The bounds define acceptable data formats only.

### POST /api/telemetry/rover

```json
{
  "device_id": "rover-01", "source": "hardware", "mode": "idle",
  "moving": false, "obstacle_cm": 83.4, "target_locked": false,
  "camera_ready": true, "stop_reason": null, "control_id": "ad31cf091ea447f2"
}
```

| Field | Accepted value |
| --- | --- |
| `mode` | `idle`, `manual`, `follow` or `emergency_stop` |
| `moving` | Boolean indicating nonzero commanded motor output. Always false in idle or emergency stop. |
| `obstacle_cm` | Positive distance in centimetres or `null` for missing, stale or invalid sonar. Never interpret no echo as clear. |
| `target_locked` | Boolean. Required true in follow mode. |
| `camera_ready` | Boolean indicating a fresh preview is available. |
| `stop_reason` | `null`, `operator`, `watchdog`, `connection_lost`, `obstacle`, `sensor_unavailable`, `target_lost`, `fault` or `emergency_stop` |
| `control_id` | Current one-use identifier in idle or emergency stop on hardware. Otherwise `null`. See [Rover control](#rover-control). |

In manual and follow modes require valid sonar and a null stop reason.
Emergency mode and the emergency reason must occur together.
Reject follow without a ready camera. Apply the same rules to mock status.

### Common acknowledgement

```json
{"device_id":"band-01","source":"hardware","received_at":"2026-12-19T12:00:00.123Z"}
```

Echo the accepted identity. Commit the device update and band or barn reading
together before responding. For the rover, commit the device update and
replace its in-memory status before responding. Failed writes return 503
without updating freshness. No historical rover readings are promised.

## Dashboard queries

A route without listed parameters accepts none. List responses use `items`
and return an empty array for no matches. An explicit unknown device returns
404. A device of the wrong kind returns 422. Timestamps and identities use
the same formats as telemetry.

### GET /api/health

Return `{"status":"ok"}` if the application and local database are ready.
Return 503 `storage_unavailable` if the database cannot be used. An offline
device does not imply a failed backend.

### GET /api/devices

Return all known devices in ascending ID order. `kind` is `band`, `barn` or
`rover`. `last_seen_at` is the most recent accepted receipt time.

```json
{"items":[{"device_id":"band-01","kind":"band","source":"hardware","online":true,"last_seen_at":"2026-12-19T12:00:00.123Z"}]}
```

### GET /api/readings/latest

Optional `device_id` selects one band or barn. Without it, return the newest
reading per band and barn in ascending ID order, including offline devices.
Each item is the original telemetry object plus `received_at`. Use the devices
response for freshness. The same item format applies to history.

```json
{
  "items": [{
    "device_id": "band-01", "animal_id": "cow-01", "source": "hardware",
    "heart_rate_bpm": 72, "spo2_pct": 97, "contact_temp_c": 37.2,
    "activity": 0.04, "signal_quality": "good",
    "received_at": "2026-12-19T12:00:00.123Z"
  }]
}
```

### GET /api/readings/history

Require `device_id` (band or barn). Optional `to` defaults to laptop UTC now,
`from` defaults to one hour before `to`, and `limit` defaults to 100. Require
`from < to`, a span of at most 24 hours and a limit of 1–500. Include `from`,
exclude `to`. Return the newest matching rows first, breaking ties by newest
insertion. Use that same tie-break for latest.

To retrieve the last 20 readings within the default hour, send

`GET /api/readings/history?device_id=band-01&limit=20`

### GET /api/alerts

Optional filters are `device_id` and `state` (`active` or `resolved`, both
states by default). Optional `limit` is 1–100, default 50. Return most recently
opened first, then descending integer `id`. Each alert has a stable positive
ID, a short machine-readable `kind`, a display `message`, and `resolved_at`
set to `null` only while active. `animal_id` is null when inapplicable.

```json
{
  "items": [{
    "id": 7, "device_id": "band-01", "animal_id": "cow-01",
    "source": "hardware", "kind": "device_offline", "state": "active",
    "message": "Band has stopped reporting.",
    "opened_at": "2026-12-19T12:00:06.123Z", "resolved_at": null
  }]
}
```

## Symptom checker

### GET /api/diseases

Return a catalogue of symptoms and conditions. IDs are stable lowercase
strings matching `^[a-z][a-z0-9_]{0,63}$`. Use IDs in requests and names for
display. Each condition lists the symptom IDs associated with it. The
examples below use fictional labels to illustrate the format.

```json
{
  "symptoms": [{"id":"sign_a","name":"Example sign"}],
  "diseases": [{"id":"condition_a","name":"Example condition","symptom_ids":["sign_a"]}]
}
```

### POST /api/disease-check

Send 1–20 distinct symptom IDs from the catalogue. Reject unknown IDs and
duplicates with 422. Return up to three matching conditions in descending
rank of support, breaking ties by ascending disease ID. Array position is
the rank. Return an empty `results` array if none match. Always include
guidance. Never present an uncalibrated score as a diagnostic probability.

```json
{"symptom_ids":["sign_a"]}
```

```json
{
  "results": [{"disease_id":"condition_a","matched_symptom_ids":["sign_a"]}],
  "guidance": "These suggestions are experimental. Consult a veterinarian."
}
```

## Rover control

### GET /api/rover/status

Require `device_id` for either rover. Return the last accepted report with
its receipt time. After a laptop restart the report may be missing even for
a known rover. In that case return `online: false` with both `received_at`
and `status` null. Offline status is historical. Never infer the actual motor
state from missing telemetry or enable motion with an offline identifier.

```json
{
  "online": true, "received_at": "2026-12-19T12:00:00.123Z",
  "status": {
    "device_id": "rover-01", "source": "hardware", "mode": "idle",
    "moving": false, "obstacle_cm": 83.4, "target_locked": false,
    "camera_ready": true, "stop_reason": null, "control_id": "ad31cf091ea447f2"
  }
}
```

### POST /api/rover/command

The operator sends a JSON object with `device_id` and `action` plus exactly
the additional fields below. Only `rover-01` can receive commands. Flask
authenticates and validates, then forwards the same object to
`LMS_ROVER_URL/api/rover/command`. The Pi independently authenticates,
validates and applies its local safety checks. Respond only with the Pi's
decision. Never queue commands or acknowledge an unconfirmed stop.

| Action | Additional fields | Local effect |
| --- | --- | --- |
| `manual` | `control_id`, `direction`, `speed_pct` | From idle, drive while the control is held. Direction is `forward`, `backward`, `left` or `right`. Turns pivot in place. Speed is an integer 1–100 percent of the locally limited speed. |
| `follow` | `control_id` | From idle, lock the visible cow nearest the centre of the image. Reject if no unambiguous target. Track only that target. |
| `renew` | `control_id` | Extend the current manual or follow command without changing it. Reject in idle or emergency stop. |
| `stop` | None | Immediately zero both motor outputs. Return to idle unless emergency stop is latched. |
| `emergency_stop` | None | Immediately zero both motor outputs and latch emergency stop. |
| `reset` | `control_id` | Only from emergency stop, after an explicit operator action and safe local checks. Clear the latch and return to stationary idle. |

Example request and corresponding acknowledgement:

```json
{"device_id":"rover-01","action":"manual","direction":"forward","speed_pct":20,"control_id":"ad31cf091ea447f2"}
```

```json
{"device_id":"rover-01","accepted":true,"mode":"manual","control_id":"2d7b8b41f8e703d1"}
```

A success always returns these four fields with the resulting mode and next
identifier. Acceptance confirms only the control decision. The operator can
use the new identifier to renew, or issue an emergency stop independently.

```json
{"device_id":"rover-01","action":"renew","control_id":"2d7b8b41f8e703d1"}
```

```json
{"device_id":"rover-01","action":"emergency_stop"}
```

**Ordering and expiry**

1. The Pi generates a fresh `control_id` of 16 lowercase hexadecimal characters
   at startup and after every accepted command or local stop transition.
   Invalidate the previous identifier on a control disconnect even in idle.
   It identifies the current decision and never replaces authentication.
   Publish the stationary ID in status. During active control, only the
   acknowledgement supplies the next renewal ID. Consume IDs atomically.
2. Require the current ID for every action except the two stops. Reject stale
   or reused IDs with 409. Both stops take priority, are safe to repeat and
   invalidate outstanding commands. Forward them even if status is stale
   or missing. Never allow a delayed renewal to restart a stopped rover.
3. The dashboard renews every 200 ms while manual input is held or supervised
   follow remains enabled. Only one motion request may be in flight. Release,
   direction change, focus loss or loss of a motion response cancels renewal and
   sends a stop immediately. A stop must not wait behind a pending response.
   Ignore late replies. A new movement requires a fresh operator action.
4. The Pi starts the 500 ms timer on a valid manual or follow decision and
   restarts it only on a valid, timely renewal. Check expiry before processing
   a renewal. Stop immediately on known control loss or at expiry, whichever
   comes first. Status updates and camera traffic never reset this timer.
5. Check clearance locally before and during all movement. Stop both motors
   on unsafe, missing or stale sonar, driver faults, or loss of the selected
   target in follow mode. Inhibit motion until local clearance and sensor
   freshness limits have been validated for the chassis. Reject any
   direction without verified clearance, including reverse and turns.
   Do not move to search for a lost target. Never resume automatically after a stop, reset or
   reconnection. Preserve an emergency latch across restarts. If its state
   is uncertain, keep motion disabled until explicitly reset.

### GET /api/rover/frame

Require `device_id` on the laptop. If the selected rover is offline or
`camera_ready` is false, return 503. For the physical rover, Flask fetches one JPEG from
`LMS_ROVER_URL/api/rover/frame` with no query string. For `sim-rover-01`,
serve a labelled local mock JPEG supplied by the simulator. Refresh mock
frames independently of status reports while online. Never fall back
between sources. Return raw `image/jpeg` with `X-LMS-Device-ID` and
`X-LMS-Source` identifying the selected device. On either route return 503
if no fresh frame is available. Skip overlapping preview requests.

## Errors

Return a JSON object containing a stable code and a short, safe message.
Include `field` only when a single input caused the error. Do not echo
credentials, stack traces or storage details.

```json
{"error":{"code":"validation_error","message":"Expected a percentage from 0 to 100.","field":"humidity_pct"}}
```

| HTTP | Code | When |
| --- | --- | --- |
| 400 | `invalid_json` | Empty, malformed or duplicate-key JSON |
| 401 | `unauthorized` | Token missing or invalid. Send `WWW-Authenticate: LMS realm="lms"`. |
| 403 | `forbidden` | Wrong role, identity, source, origin or network scope |
| 404 | `not_found` | Unknown path or device in a query |
| 405 | `method_not_allowed` | Wrong method. Include the `Allow` header. |
| 409 | `stale_control`, `unsafe_state`, `simulation_read_only` | Expired or wrong ID, invalid mode or unsafe motion, or an attempt to command the mock rover |
| 415 | `unsupported_media_type` | POST body is not declared as JSON |
| 422 | `validation_error` | Wrong shape, field, type, range or query value |
| 500 | `internal_error` | Unexpected server failure |
| 502 | `rover_response_error` | Invalid upstream reply or rejected laptop credential |
| 503 | `storage_unavailable`, `rover_offline`, `frame_unavailable`, `unavailable` | Storage failure, offline or unreachable rover, stale or missing frame, or disabled service |
| 504 | `rover_timeout` | No command reply within 400 ms or no frame reply within 1 s |

For a physical rover marked offline, reject commands other than the two
stops and reject preview requests with 503. Both stops still use the normal
forwarding timeout. Relay a valid rover safety rejection unchanged. A timeout
leaves the result unknown. Show the operator that the stop is unconfirmed,
cease renewals and use the local power cut if necessary.
