"""Send synthetic band and barn readings to the LMS laptop using HTTP."""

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


def readings(kind, number, seed):
    """Keep a separate baseline and repeatable sequence for each device."""
    device_id = f"sim-{kind}-{number:02d}"
    identity = {"device_id": device_id, "source": "simulation"}
    if kind == "band":
        identity.update(animal_id=f"sim-cow-{number:02d}", signal_quality="good")

    rng = random.Random(f"{seed}:{device_id}")
    fields = MEASUREMENTS[kind]
    baseline = {name: rng.uniform(low, high) for name, (low, high, _, _) in fields.items()}
    current = baseline.copy()
    while True:
        report = identity.copy()
        for name, (_, _, deviation, digits) in fields.items():
            # Move partway towards a bounded target, keeping the unrounded state.
            target = baseline[name] + rng.uniform(-deviation, deviation)
            current[name] += 0.2 * (target - current[name])
            report[name] = round(current[name], digits)
        yield report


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
    parser.add_argument(
        "--interval", type=float, default=os.getenv("LMS_SIMULATOR_INTERVAL_S") or "2",
        help="Seconds between reports. Match the backend's LMS_SIMULATOR_INTERVAL_S (default 2).",
    )
    args = parser.parse_args()
    if not (1 <= args.animals <= 99 and 1 <= args.stations <= 99):
        parser.error("--animals and --stations must each be between 1 and 99")
    if args.interval <= 0 or not math.isfinite(3 * args.interval):
        parser.error("The reporting interval must be finite and positive")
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
        (kind, readings(kind, number, args.seed))
        for kind, count in (("band", args.animals), ("barn", args.stations))
        for number in range(1, count + 1)
    ]
    print(
        f"Simulation  animals={args.animals}  stations={args.stations}  "
        f"seed={args.seed}  interval={args.interval:g}s. Press Ctrl+C to stop.",
        flush=True,
    )
    while True:
        started = time.monotonic()
        failure = None
        for kind, samples in devices:
            report = next(samples)
            if failure:
                # Keep every sequence advancing, even while the laptop is down.
                continue
            try:
                post(opener, origin, token, kind, report, min(2.0, args.interval))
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
        remaining = args.interval - (time.monotonic() - started)
        if remaining > 0:
            time.sleep(remaining)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        print("\nSimulation stopped.")
