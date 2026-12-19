"""Send synthetic band, barn and optional read-only rover reports to the LMS laptop."""

import argparse
import json
import math
import os
import random
import re
import signal
import sys
import time
from http.client import HTTPException
from itertools import count
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


# Baseline minimum, baseline maximum, maximum deviation and decimal places.
# These are demonstration settings only and have no veterinary validation.
MEASUREMENTS = {
    "band": {
        "heart_rate_bpm": (64, 76, 6, 1),
        "spo2_pct": (96, 98.5, 1.2, 1),
        "contact_temp_c": (36.6, 37.6, 0.25, 2),
        "activity": (0.035, 0.085, 0.025, 3),
    },
    "barn": {
        "temperature_c": (24, 28, 0.6, 2),
        "humidity_pct": (52, 68, 2, 1),
        "pressure_hpa": (1005, 1015, 0.8, 2),
        "roll_deg": (-3, 3, 1.5, 1),
        "pitch_deg": (-3, 3, 1.5, 1),
    },
}

SCENARIOS = (
    "normal", "high-temperature", "high-heart-rate", "low-activity", "high-activity",
    "heat-stress", "missing", "poor-signal", "disconnect", "reconnect", "rover-emergency",
)
BASELINE_REPORTS = 10
RAMP_REPORTS = 6
SILENT_INTERVALS = 6  # Longer than the backend's three-interval expiry.


def apply_scenario(report, scenario, step):
    """Change only the current sample. Silence means no HTTP request at all."""
    elapsed = step - BASELINE_REPORTS
    if elapsed < 0:
        return report

    fraction = min(1, (elapsed + 1) / RAMP_REPORTS)
    if report["device_id"] == "sim-band-01":
        if scenario == "disconnect" or (scenario == "reconnect" and elapsed < SILENT_INTERVALS):
            return None
        if scenario == "high-temperature":
            report["contact_temp_c"] = round(report["contact_temp_c"] + 2.5 * fraction, 2)
        elif scenario == "high-heart-rate":
            report["heart_rate_bpm"] = round(report["heart_rate_bpm"] + 35 * fraction, 1)
        elif scenario in ("low-activity", "high-activity"):
            change = -0.9 if scenario == "low-activity" else 2.5
            report["activity"] = round(report["activity"] * (1 + change * fraction), 3)
        elif scenario == "poor-signal":
            report.update(signal_quality="poor", heart_rate_bpm=None, spo2_pct=None)
        elif scenario == "missing":
            report.update(dict.fromkeys(MEASUREMENTS["band"]), signal_quality=None)
    elif report["device_id"] == "sim-barn-01":
        if scenario == "heat-stress":
            report["temperature_c"] = round(report["temperature_c"] + 13 * fraction, 2)
            report["humidity_pct"] = round(report["humidity_pct"] + 22 * fraction, 1)
        elif scenario == "missing":
            report.update(dict.fromkeys(MEASUREMENTS["barn"]))
    return report


def readings(kind, number, seed, scenario="normal"):
    """Keep a separate baseline and repeatable sequence for each device."""
    device_id = f"sim-{kind}-{number:02d}"
    identity = {"device_id": device_id, "source": "simulation"}
    if kind == "band":
        identity.update(animal_id=f"sim-cow-{number:02d}", signal_quality="good")

    rng = random.Random(f"{seed}:{device_id}")
    fields = MEASUREMENTS[kind]
    baseline = {name: rng.uniform(low, high) for name, (low, high, _, _) in fields.items()}
    current = baseline.copy()
    for step in count():
        report = identity.copy()
        for name, (_, _, deviation, digits) in fields.items():
            # Move partway towards a bounded target, keeping the unrounded state.
            target = baseline[name] + rng.uniform(-deviation, deviation)
            current[name] += 0.2 * (target - current[name])
            report[name] = round(current[name], digits)
        yield apply_scenario(report, scenario, step)


def rover_reports(scenario):
    """Report a short mock drive and a stationary stop, without issuing commands."""
    for step in count():
        mode, reason = "idle", None
        if 3 <= step < 7:
            mode = "manual"
        elif step >= 7:
            if scenario == "rover-emergency":
                mode = reason = "emergency_stop"
            else:
                reason = "operator"
        yield {
            "device_id": "sim-rover-01", "source": "simulation",
            "mode": mode, "moving": mode == "manual",
            "obstacle_cm": 120 - 10 * min(4, max(0, step - 2)),
            "target_locked": False, "camera_ready": False,
            "stop_reason": reason, "control_id": None,
        }


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(opener, origin, token, kind, report, timeout):
    request = Request(
        f"{origin}/api/telemetry/{kind}",
        data=json.dumps(report, allow_nan=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    request.add_unredirected_header("Authorization", f"LMS {token}")
    with opener.open(request, timeout=timeout) as response:
        receipt = json.loads(response.read(1024))
        if (
            response.status != 200 or not isinstance(receipt, dict)
            or receipt.get("device_id") != report["device_id"]
            or receipt.get("source") != "simulation"
            or not isinstance(receipt.get("received_at"), str)
        ):
            raise ValueError("Unexpected telemetry acknowledgement")


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Set LMS_SIMULATOR_TOKEN in the environment. "
               "LMS_LAPTOP_URL defaults to http://127.0.0.1:5000.",
    )
    parser.add_argument("--animals", type=int, default=3, help="Simulated animals (1–99, default 3)")
    parser.add_argument("--stations", type=int, default=1, help="Barn stations (1–99, default 1)")
    parser.add_argument("--seed", type=int, default=42, help="Repeatable random seed (default 42)")
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal", help="Scenario (default normal)")
    parser.add_argument("--duration", type=float, metavar="SECONDS", help="Stop after this many seconds")
    parser.add_argument("--rover", action="store_true", help="Include read-only sim-rover-01 status")
    parser.add_argument(
        "--interval", type=float, default=os.getenv("LMS_SIMULATOR_INTERVAL_S") or "2",
        help="Seconds between reports. Match the backend's LMS_SIMULATOR_INTERVAL_S (default 2).",
    )
    args = parser.parse_args()
    if not (1 <= args.animals <= 99 and 1 <= args.stations <= 99):
        parser.error("--animals and --stations must each be between 1 and 99")
    if args.interval <= 0 or not math.isfinite(3 * args.interval):
        parser.error("The reporting interval must be finite and positive")
    if args.duration is not None and (args.duration <= 0 or not math.isfinite(args.duration)):
        parser.error("--duration must be finite and positive")
    if args.scenario == "rover-emergency" and not args.rover:
        parser.error("--scenario rover-emergency requires --rover")
    return args


def laptop_origin():
    value = os.getenv("LMS_LAPTOP_URL") or "http://127.0.0.1:5000"
    try:
        url = urlsplit(value)
        if (
            url.scheme in ("http", "https") and url.hostname and url.port != 0
            and url.username is None and url.path in ("", "/")
            and not url.query and not url.fragment
            and value.isprintable() and not any(c.isspace() for c in value)
        ):
            return f"{url.scheme}://{url.netloc}"
    except ValueError:
        pass
    raise SystemExit("LMS_LAPTOP_URL must be an HTTP(S) origin without credentials or a path")


def main():
    args = parse_args()
    origin = laptop_origin()
    token = os.getenv("LMS_SIMULATOR_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise SystemExit("Set LMS_SIMULATOR_TOKEN to the same valid simulator token as Flask")

    opener = build_opener(ProxyHandler({}), NoRedirect())
    devices = [
        (kind, readings(kind, number, args.seed, args.scenario))
        for kind, size in (("band", args.animals), ("barn", args.stations))
        for number in range(1, size + 1)
    ]
    if args.rover:
        devices.append(("rover", rover_reports(args.scenario)))
    print(
        f"Simulation  animals={args.animals}  stations={args.stations}  "
        f"seed={args.seed}  interval={args.interval:g}s  scenario={args.scenario}  "
        f"rover={args.rover}. Press Ctrl+C to stop.",
        flush=True,
    )
    deadline = time.monotonic() + args.duration if args.duration else math.inf
    while time.monotonic() < deadline:
        started = time.monotonic()
        failure = None
        for kind, samples in devices:
            report = next(samples)
            if report is None or failure:
                # Keep every sequence advancing, even while the laptop is down.
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                post(opener, origin, token, kind, report, min(2.0, args.interval, remaining))
            except HTTPError as exc:
                exc.close()
                if 300 <= exc.code < 500 and exc.code not in (408, 429):
                    raise SystemExit(f"Telemetry rejected for {report['device_id']} (HTTP {exc.code})")
                failure = f"HTTP {exc.code}"
            except (OSError, HTTPException, ValueError):
                failure = "Connection failed or acknowledgement unavailable"
        if failure:
            print(f"{failure}. Dropping unsent reports until the next sample.", file=sys.stderr)

        # Account for time spent posting. Never catch up by replaying old samples.
        remaining = min(started + args.interval, deadline) - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        print("\nSimulation stopped.")
