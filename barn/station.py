"""Mobile barn station: send Sense HAT readings to the laptop every 5 seconds.

Run on the Raspberry Pi with: python3 barn/station.py
"""

import json
import logging
import os
import re
import signal
import sys
import time
import urllib.request
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit

from sensors import open_sense_hat, read_measurements

log = logging.getLogger(__name__)

REPORT_INTERVAL_S = 5.0
# Applies to connecting and again to the response.
HTTP_TIMEOUT_S = 2.0
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")

# Dim colours on four LEDs, to limit heat next to the sensors.
OFF = (0, 0, 0)
STATUS_COLOURS = {
    "starting": (0, 0, 80),
    "ok": (0, 80, 0),
    "readings missing": (80, 50, 0),
    "laptop unavailable": (80, 0, 0),
}
STATUS_PIXELS = {27, 28, 35, 36}


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Turn redirects into errors, so the token stays with the laptop."""

    def redirect_request(self, *args):
        return None


# An empty proxy map stops proxy settings from receiving the token.
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirects)


def load_settings():
    """Return the laptop URL and token. Never repeat their values in errors."""
    url = os.environ.get("LMS_LAPTOP_URL", "")
    token = os.environ.get("LMS_BARN_TOKEN", "")
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme in ("http", "https")
            and parts.hostname
            and parts.port != 0
            and url == f"{parts.scheme}://{parts.netloc}"
            and "@" not in parts.netloc
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("LMS_LAPTOP_URL must look like http://192.168.50.2:5000")
    if not TOKEN.fullmatch(token):
        raise ValueError("LMS_BARN_TOKEN must be 32 to 128 letters, digits, - or _")
    return url, token


def send_report(url, token, readings):
    """Send one report. Return an error description, or None once accepted."""
    body = {"device_id": "barn-01", "source": "hardware", **readings}
    request = urllib.request.Request(
        f"{url}/api/telemetry/barn",
        data=json.dumps(body, allow_nan=False).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"LMS {token}"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=HTTP_TIMEOUT_S) as response:
            return None if response.status == 200 else f"HTTP {response.status}"
    except HTTPError as problem:
        problem.close()
        return f"HTTP {problem.code}"
    except (OSError, HTTPException) as problem:
        return str(getattr(problem, "reason", "") or type(problem).__name__)


def show_colour(sense, colour):
    """Set the status LEDs with one short write. Never scroll text here."""
    if sense is None:
        return
    try:
        sense.set_pixels([colour if i in STATUS_PIXELS else OFF for i in range(64)])
    except OSError as problem:
        log.warning("LED update failed: %s", problem)


def run(url, token):
    """Report fresh readings until interrupted. Failed reports are dropped."""
    sense = None
    previous = None
    due = time.monotonic()
    try:
        while True:
            if sense is None:
                sense = open_sense_hat()
                show_colour(sense, STATUS_COLOURS["starting"])
            readings = read_measurements(sense)
            problem = send_report(url, token, readings)
            if problem:
                status = "laptop unavailable"
            elif None in readings.values():
                status = "readings missing"
            else:
                status = "ok"
            show_colour(sense, STATUS_COLOURS[status])
            if (status, problem) != previous:
                log.info("Status: %s%s", status, f" ({problem})" if problem else "")
                previous = (status, problem)
            # After an overrun, continue from now instead of catching up.
            due = max(due + REPORT_INTERVAL_S, time.monotonic())
            time.sleep(max(0, due - time.monotonic()))
    finally:
        show_colour(sense, OFF)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        url, token = load_settings()
    except ValueError as problem:
        sys.exit(str(problem))
    # Exit through the cleanup in run() when a service manager stops the station.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        run(url, token)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
