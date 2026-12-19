"""Laptop HTTP endpoints for the Livestock Monitoring System."""

import json
import math
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from ipaddress import ip_address, ip_network
from secrets import compare_digest
from urllib.parse import urlsplit

from flask import Flask, jsonify, request
from werkzeug.exceptions import BadRequest, HTTPException

from backend.database import TelemetryStore


TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")
LAN_NETWORKS = tuple(
    map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
)
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
REPORT_FIELDS = {
    "band": {
        "animal_id", "heart_rate_bpm", "spo2_pct", "contact_temp_c",
        "activity", "signal_quality",
    },
    "barn": {"temperature_c", "humidity_pct", "pressure_hpa", "roll_deg", "pitch_deg"},
    "rover": {
        "mode", "moving", "obstacle_cm", "target_locked", "camera_ready",
        "stop_reason", "control_id",
    },
}


def load_tokens():
    tokens = {}
    for role in (*REPORT_FIELDS, "simulator", "rover_control"):
        name = f"LMS_{role.upper()}_TOKEN"
        value = os.environ.get(name, "")
        if not value:
            continue
        if not TOKEN.fullmatch(value) or value in tokens.values():
            raise ValueError(f"{name} must be a valid, distinct LMS token")
        tokens[role] = value
    return tokens


def authenticated_role(tokens):
    scheme, _, supplied = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "lms" and TOKEN.fullmatch(supplied):
        for role, expected in tokens.items():
            if compare_digest(supplied, expected):
                return role
    return None


def error(status, code, message, field=None):
    detail = {"code": code, "message": message}
    if field is not None:
        detail["field"] = field
    response = jsonify(error=detail)
    response.status_code = status
    if status == 401:
        response.headers["WWW-Authenticate"] = 'LMS realm="lms"'
    return response


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def finite_number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def identity_error(kind, role, report):
    simulated = role == "simulator"
    source = "simulation" if simulated else "hardware"
    if not isinstance(report["source"], str) or not isinstance(report["device_id"], str):
        return error(422, "validation_error", "Source and device ID must be strings.")
    if report["source"] != source:
        return error(403, "forbidden", "Source does not match credential.", "source")

    device_id = report["device_id"]
    if simulated and kind != "rover":
        allowed = re.fullmatch(rf"sim-{kind}-(?:0[1-9]|[1-9][0-9])", device_id)
    else:
        allowed = device_id == ("sim-" if simulated else "") + kind + "-01"
    if not allowed:
        return error(403, "forbidden", "Device not permitted on this route.", "device_id")

    if kind == "band":
        animal = report["animal_id"]
        if not isinstance(animal, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", animal):
            return error(422, "validation_error", "Invalid animal ID.", "animal_id")
        if animal.startswith("sim-") != simulated:
            return error(403, "forbidden", "Animal ID conflicts with source.", "animal_id")
    return None


def storage_unavailable():
    return error(503, "storage_unavailable", "Telemetry storage is unavailable.")


def reading_error(kind, report):
    # SQLite can silently coerce numeric strings and booleans to REAL.
    if kind == "rover":
        measurements = ("obstacle_cm",)
    else:
        measurements = REPORT_FIELDS[kind] - {"animal_id", "signal_quality"}
    for field in measurements:
        value = report[field]
        if value is not None and type(value) not in (int, float):
            return error(422, "validation_error", "Expected a number or null.", field)
    if kind == "band" and report["signal_quality"] not in (None, "good", "poor"):
        return error(422, "validation_error", "Invalid pulse signal quality.", "signal_quality")
    if kind == "rover":
        # Rover reports live in memory, so no table constraints guard their state.
        for field in ("moving", "target_locked", "camera_ready"):
            if type(report[field]) is not bool:
                return error(422, "validation_error", "Expected a boolean.", field)
        mode = report["mode"]
        if mode not in ("idle", "manual", "follow", "emergency_stop"):
            return error(422, "validation_error", "Invalid rover mode.", "mode")
        if report["obstacle_cm"] is not None and report["obstacle_cm"] <= 0:
            return error(422, "validation_error", "Expected a positive distance.", "obstacle_cm")
        reason = report["stop_reason"]
        if reason not in (
            None, "operator", "watchdog", "connection_lost", "obstacle",
            "sensor_unavailable", "target_lost", "fault", "emergency_stop",
        ):
            return error(422, "validation_error", "Invalid stop reason.", "stop_reason")
        stationary = mode in ("idle", "emergency_stop")
        if (mode == "emergency_stop") != (reason == "emergency_stop"):
            return error(422, "validation_error", "Inconsistent emergency state.")
        if stationary and report["moving"]:
            return error(422, "validation_error", "Stationary rover reports motion.", "moving")
        if not stationary and (report["obstacle_cm"] is None or reason is not None):
            return error(422, "validation_error", "Inconsistent drive state.")
        if mode == "follow" and not (report["target_locked"] and report["camera_ready"]):
            return error(422, "validation_error", "Follow requires a camera and target.")
        control = report["control_id"]
        if stationary and report["source"] == "hardware":
            if not isinstance(control, str) or not re.fullmatch(r"[0-9a-f]{16}", control):
                return error(422, "validation_error", "Invalid control ID.", "control_id")
        elif control is not None:
            return error(422, "validation_error", "Expected a null control ID.", "control_id")
    return None


def origin(url):
    return url.scheme, url.hostname, url.port or (443 if url.scheme == "https" else 80)


def create_app():
    app = Flask(__name__, static_folder=None)
    app.config["PROVIDE_AUTOMATIC_OPTIONS"] = False
    app.url_map.merge_slashes = False
    tokens = load_tokens()
    laptop = urlsplit(os.environ.get("LMS_LAPTOP_URL", ""))
    if laptop.geturl() and (
        laptop.scheme not in ("http", "https")
        or not laptop.hostname
        or laptop.username is not None
        or laptop.path not in ("", "/")
        or laptop.query or laptop.fragment or laptop.port == 0
    ):
        raise ValueError("LMS_LAPTOP_URL must be an HTTP(S) origin")

    store = TelemetryStore(os.environ.get("LMS_DB_PATH") or "livestock.sqlite3")
    app.extensions["telemetry"] = store
    if not store.ready():
        app.logger.warning("Telemetry storage unavailable. Will retry on the next request.")

    @app.before_request
    def restrict_access():
        # Use the direct peer. This application does not sit behind a proxy.
        try:
            peer = ip_address(request.remote_addr or "")
            host = urlsplit(request.host_url)
            if not host.hostname or host.username is not None or host.port == 0:
                return error(403, "forbidden", "Invalid host.")
            local = peer.is_loopback and host.hostname in LOOPBACK_HOSTS
            lan = origin(host) == origin(laptop) and (
                peer.is_loopback or any(peer in net for net in LAN_NETWORKS)
            )
        except ValueError:
            return error(403, "forbidden", "Invalid network address.")
        if not local and not (lan and request.endpoint in ("telemetry", "health", None)):
            return error(403, "forbidden", "Network access denied.")
        browser_origin = request.headers.get("Origin")
        if browser_origin is not None and (
            not local or browser_origin != request.host_url.rstrip("/")
        ):
            return error(403, "forbidden", "Origin not permitted.")

    @app.after_request
    def prevent_caching(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        if exc.code == 405:
            response = error(405, "method_not_allowed", "Method not allowed.")
            response.allow.update(exc.valid_methods or ())
            return response
        if exc.code == 404:
            return error(404, "not_found", "Unknown path.")
        if exc.code == 400:
            return error(400, "invalid_json", "Invalid request body.")
        return error(500, "internal_error", "Internal server error.")

    @app.get("/api/health")
    def health():
        if request.query_string or request.stream.read(1):
            return error(422, "validation_error", "Health accepts no parameters or body.")
        if not store.ready():
            return storage_unavailable()
        return jsonify(status="ok")

    @app.post("/api/telemetry/band", defaults={"kind": "band"})
    @app.post("/api/telemetry/barn", defaults={"kind": "barn"})
    @app.post("/api/telemetry/rover", defaults={"kind": "rover"})
    def telemetry(kind):
        received_tick = time.monotonic()
        received_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        received_at = received_at.replace("+00:00", "Z")
        role = authenticated_role(tokens)
        if role is None:
            return error(401, "unauthorized", "Missing or invalid credential.")
        if role not in (kind, "simulator"):
            return error(403, "forbidden", "Credential not permitted on this route.")
        if request.query_string:
            return error(422, "validation_error", "Telemetry accepts no query parameters.")
        charset = request.mimetype_params.get("charset", "utf-8").lower()
        if request.mimetype != "application/json" or charset not in ("utf-8", "utf8"):
            return error(415, "unsupported_media_type", "Use UTF-8 application/json.")
        try:
            report = json.loads(
                request.get_data().decode("utf-8"),
                object_pairs_hook=unique_object,
                parse_float=finite_number,
                parse_constant=finite_number,
            )
        except (ValueError, RecursionError, BadRequest):
            return error(400, "invalid_json", "Expected valid UTF-8 JSON with unique keys.")
        if not isinstance(report, dict):
            return error(422, "validation_error", "Expected a JSON object.")
        required = REPORT_FIELDS[kind] | {"device_id", "source"}
        if report.keys() != required:
            return error(422, "validation_error", "Missing or unexpected telemetry fields.")
        problem = identity_error(kind, role, report) or reading_error(kind, report)
        if problem is not None:
            return problem
        try:
            store.save(kind, report, received_at, received_tick)
        except sqlite3.Error as exc:
            if getattr(exc, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_CHECK":
                return error(422, "validation_error", "Inconsistent or out-of-range reading.")
            return storage_unavailable()
        except OverflowError:
            return error(422, "validation_error", "Number outside the storage range.")
        return jsonify(
            device_id=report["device_id"], source=report["source"], received_at=received_at,
        )

    return app
