"""Durable telemetry history and per-process device state."""

import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from weakref import finalize

from backend.anomaly import HEALTH_MESSAGES, HealthDetector, HeatThresholds, offline_changes


SCHEMA = """
BEGIN;
CREATE TABLE IF NOT EXISTS devices (
    device_id    TEXT PRIMARY KEY NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('band', 'barn', 'rover')),
    source       TEXT NOT NULL CHECK (source IN ('hardware', 'simulation')),
    last_seen_at TEXT NOT NULL,
    CHECK ((source = 'simulation') = (substr(device_id, 1, 4) = 'sim-'))
);

CREATE TABLE IF NOT EXISTS band_readings (
    id             INTEGER PRIMARY KEY,
    device_id      TEXT NOT NULL REFERENCES devices(device_id),
    received_at    TEXT NOT NULL,
    animal_id      TEXT NOT NULL,
    heart_rate_bpm REAL CHECK (heart_rate_bpm > 0),
    spo2_pct       REAL CHECK (spo2_pct > 0 AND spo2_pct <= 100),
    contact_temp_c REAL,
    activity       REAL CHECK (activity >= 0),
    signal_quality TEXT CHECK (signal_quality IN ('good', 'poor')),
    CHECK (signal_quality IS 'good' OR (heart_rate_bpm IS NULL AND spo2_pct IS NULL))
);
CREATE INDEX IF NOT EXISTS band_device_time
    ON band_readings(device_id, received_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS barn_readings (
    id            INTEGER PRIMARY KEY,
    device_id     TEXT NOT NULL REFERENCES devices(device_id),
    received_at   TEXT NOT NULL,
    temperature_c REAL,
    humidity_pct  REAL CHECK (humidity_pct BETWEEN 0 AND 100),
    pressure_hpa  REAL CHECK (pressure_hpa > 0),
    roll_deg      REAL CHECK (roll_deg >= -180 AND roll_deg < 180),
    pitch_deg     REAL CHECK (pitch_deg >= -180 AND pitch_deg < 180)
);
CREATE INDEX IF NOT EXISTS barn_device_time
    ON barn_readings(device_id, received_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY,
    device_id     TEXT NOT NULL REFERENCES devices(device_id),
    source        TEXT NOT NULL CHECK (source IN ('hardware', 'simulation')),
    animal_id     TEXT,
    kind          TEXT NOT NULL,
    message       TEXT NOT NULL,
    opened_at     TEXT NOT NULL,
    resolved_at   TEXT CHECK (resolved_at >= opened_at),
    baseline_json TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS alerts_open
    ON alerts(device_id, source, kind, coalesce(animal_id, '')) WHERE resolved_at IS NULL;
CREATE INDEX IF NOT EXISTS alerts_time ON alerts(opened_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS alerts_device_time ON alerts(device_id, opened_at DESC, id DESC);
COMMIT;
"""

REGISTER = """
INSERT INTO devices (device_id, kind, source, last_seen_at)
VALUES (:device_id, :kind, :source, :received_at)
ON CONFLICT(device_id) DO UPDATE SET last_seen_at = excluded.last_seen_at
WHERE devices.kind = excluded.kind AND devices.source = excluded.source
"""

INSERT_READING = {
    "band": """
        INSERT INTO band_readings (
            device_id, received_at, animal_id, heart_rate_bpm, spo2_pct,
            contact_temp_c, activity, signal_quality
        ) VALUES (
            :device_id, :received_at, :animal_id, :heart_rate_bpm, :spo2_pct,
            :contact_temp_c, :activity, :signal_quality
        )
    """,
    "barn": """
        INSERT INTO barn_readings (
            device_id, received_at, temperature_c, humidity_pct,
            pressure_hpa, roll_deg, pitch_deg
        ) VALUES (
            :device_id, :received_at, :temperature_c, :humidity_pct,
            :pressure_hpa, :roll_deg, :pitch_deg
        )
    """,
}

SELECT_DEVICE = "SELECT device_id, kind, source, last_seen_at FROM devices"
SELECT_READING = {
    "band": """
        SELECT device_id, received_at, animal_id, heart_rate_bpm, spo2_pct,
               contact_temp_c, activity, signal_quality
        FROM band_readings WHERE device_id = ?
    """,
    "barn": """
        SELECT device_id, received_at, temperature_c, humidity_pct,
               pressure_hpa, roll_deg, pitch_deg
        FROM barn_readings WHERE device_id = ?
    """,
}
REPORT_SECONDS = {"band": 2, "barn": 5, "rover": 1}
HEALTH_COOLDOWN_S = 30
SELECT_ALERT = """
    SELECT id, device_id, source, animal_id, kind, message, opened_at, resolved_at,
           CASE WHEN resolved_at IS NULL THEN 'active' ELSE 'resolved' END AS state
    FROM alerts
"""


def _open(db, device, kind, message, stamp, animal=None, baseline=None):
    inserted = db.execute("""
        INSERT INTO alerts (device_id, source, animal_id, kind, message, opened_at, baseline_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (device["device_id"], device["source"], animal, kind, message, stamp, baseline))
    if inserted.rowcount != 1:
        raise sqlite3.DatabaseError("Alert was not inserted")


def _resolve(db, alert_id, stamp):
    updated = db.execute("""
        UPDATE alerts SET resolved_at = max(opened_at, ?), baseline_json = NULL
        WHERE id = ? AND resolved_at IS NULL
    """, (stamp, alert_id))
    if updated.rowcount != 1:
        raise sqlite3.DatabaseError("Alert was not resolved")


class UnknownDevice(Exception):
    """The device has never successfully reported."""


class WrongDeviceKind(Exception):
    """The registered device cannot supply the requested data."""


class TelemetryStore:
    def __init__(self, path, simulator_interval=2):
        self.path = path
        self.simulator_interval = simulator_interval
        self._db = None
        # One laptop process. Serialize database access and publication of live state.
        self._lock = Lock()
        self.last_seen = {}
        self.rover_status = {}
        self.health = HealthDetector()
        self.heat = HeatThresholds()
        self._cooldowns = {}

    def _restore_health(self, db):
        # Only open health alerts need their reference samples. No live
        # timestamps, filter streaks or online state carry over from disk.
        now = datetime.now(timezone.utc)
        tick = time.monotonic()
        cutoff = (now - timedelta(seconds=HEALTH_COOLDOWN_S)).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z")
        for row in db.execute("""
            SELECT source, device_id, animal_id, kind, baseline_json, resolved_at
            FROM alerts WHERE animal_id IS NOT NULL
              AND (resolved_at IS NULL OR resolved_at > ?) ORDER BY id
        """, (cutoff,)):
            if row["resolved_at"] is None:
                self.health.restore(row, json.loads(row["baseline_json"]))
            else:
                elapsed = (now - datetime.fromisoformat(row["resolved_at"])).total_seconds()
                key = row["source"], row["device_id"], row["animal_id"], row["kind"]
                self._cooldowns[key] = tick + HEALTH_COOLDOWN_S - max(0, elapsed)

    def _connection(self):
        if self._db is None:
            db = sqlite3.connect(self.path, timeout=1, check_same_thread=False)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys = ON")
                db.executescript(SCHEMA)
                self._restore_health(db)
            except sqlite3.Error:
                db.close()
                raise
            finalize(self, db.close)
            self._db = db
        return self._db

    def ready(self):
        with self._lock:
            try:
                with self._connection() as db:
                    # Check that a write can start without changing any device.
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(SELECT_DEVICE + " LIMIT 1").fetchone()
                    db.execute(SELECT_ALERT + " LIMIT 0")
                    for query in SELECT_READING.values():
                        db.execute(query + " LIMIT 0", ("",))
            except sqlite3.Error:
                return False
            return True

    def save(self, kind, report, received_at, received_tick):
        device_id = report["device_id"]
        values = {**report, "kind": kind, "received_at": received_at}
        with self._lock:
            # An older request can finish parsing after a newer one from this device.
            previous = self.last_seen.get(device_id)
            latest = previous is None or received_tick >= previous
            pending = self.health
            resolved = []
            with self._connection() as db:
                if latest and db.execute(REGISTER, values).rowcount != 1:
                    raise sqlite3.DatabaseError("Device registration failed")
                if kind != "rover" and db.execute(INSERT_READING[kind], values).rowcount != 1:
                    raise sqlite3.DatabaseError("Reading was not inserted")
                if latest:
                    active = {
                        (row["kind"], row["animal_id"]): row["id"]
                        for row in db.execute("""
                            SELECT id, kind, animal_id FROM alerts
                            WHERE device_id = ? AND source = ? AND resolved_at IS NULL
                        """, (device_id, report["source"]))
                    }
                    offline = active.get(("device_offline", None))
                    if offline and time.monotonic() < received_tick + self._lifetime(values):
                        _resolve(db, offline, received_at)
                    if kind == "band":
                        pending = self.health.staged(report)
                        resolved = self._band_alerts(db, pending, values, active, received_tick)
                    elif kind == "barn":
                        self._heat_alert(db, values, active.get(("heat_stress", None)))

            # The transaction has committed. Never restore freshness from disk.
            if latest:
                self.health = pending
                for key in resolved:
                    self._cooldowns[key] = received_tick + HEALTH_COOLDOWN_S
                self.last_seen[device_id] = received_tick
                if kind == "rover":
                    self.rover_status[device_id] = (received_at, report.copy())

    def _band_alerts(self, db, pending, values, active, tick):
        animal = values["animal_id"]
        results = pending.evaluate(values, tick, fresh_for=self._lifetime(values))
        resolved = []
        for kind, abnormal in results.items():
            key = values["source"], values["device_id"], animal, kind
            current = active.get((kind, animal))
            if current and not abnormal:
                _resolve(db, current, values["received_at"])
                resolved.append(key)
            elif abnormal and not current and tick >= self._cooldowns.get(key, 0):
                baseline = json.dumps(pending.baseline(values, kind), allow_nan=False)
                _open(db, values, kind, HEALTH_MESSAGES[kind], values["received_at"], animal, baseline)
        return resolved

    def _heat_alert(self, db, values, current):
        station = values["source"], values["device_id"]
        reading = self.heat.evaluate(values, {station} if current else set())
        if reading is None:
            return
        if not reading.active:
            if current:
                _resolve(db, current, values["received_at"])
            return
        risk = f"{reading.risk.capitalize()} heat risk" if reading.risk else "Waiting for cooling"
        message = f"{risk} · Last measured THI {reading.thi:.1f}."
        if current:
            updated = db.execute("UPDATE alerts SET message = ? WHERE id = ?", (message, current))
            if updated.rowcount != 1:
                raise sqlite3.DatabaseError("Heat warning was not updated")
        else:
            _open(db, values, "heat_stress", message, values["received_at"])

    def _lifetime(self, device):
        interval = REPORT_SECONDS[device["kind"]]
        if device["source"] == "simulation":
            interval = self.simulator_interval
        return 3 * interval

    def _online(self, device, now):
        seen = self.last_seen.get(device["device_id"])
        return seen is not None and now < seen + self._lifetime(device)

    @staticmethod
    def _device(db, device_id, kinds):
        row = db.execute(SELECT_DEVICE + " WHERE device_id = ?", (device_id,)).fetchone()
        if row is None:
            raise UnknownDevice
        if row["kind"] not in kinds:
            raise WrongDeviceKind
        return row

    def _snapshot(self, db):
        now = time.monotonic()
        rows = db.execute(SELECT_DEVICE + " ORDER BY device_id")
        return [dict(row, online=self._online(row, now)) for row in rows]

    def devices(self):
        with self._lock:
            return self._snapshot(self._connection())

    def _reconcile(self, db):
        # Called under the store lock. Never re-enter devices() from here.
        devices = self._snapshot(db)
        offline = {(row["source"], row["device_id"]): row["id"] for row in db.execute("""
            SELECT id, source, device_id FROM alerts
            WHERE kind = 'device_offline' AND resolved_at IS NULL
        """)}
        changes = offline_changes(devices, set(offline))
        if not changes:
            return
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        for device in devices:
            key = device["source"], device["device_id"]
            if key not in changes:
                continue
            if changes[key]:
                message = f"{device['kind'].capitalize()} has stopped reporting."
                _open(db, device, "device_offline", message, stamp)
            else:
                _resolve(db, offline[key], stamp)

    def alerts(self, device_id=None, state=None, limit=50):
        with self._lock, self._connection() as db:
            filters, params = [], []
            if device_id is not None:
                self._device(db, device_id, REPORT_SECONDS)
                filters.append("device_id = ?")
                params.append(device_id)
            if state is not None:
                filters.append("resolved_at IS NULL" if state == "active" else "resolved_at IS NOT NULL")
            self._reconcile(db)
            query = SELECT_ALERT
            if filters:
                query += " WHERE " + " AND ".join(filters)
            query += " ORDER BY opened_at DESC, id DESC LIMIT ?"
            return [dict(row) for row in db.execute(query, [*params, limit])]

    def rover(self, device_id):
        with self._lock:
            device = self._device(self._connection(), device_id, ("rover",))
            stamp, status = self.rover_status.get(device_id, (None, None))
            return {
                "online": self._online(device, time.monotonic()),
                "received_at": stamp,
                "status": status,
            }

    def readings(self, device_id=None, *, start=None, end=None, limit=1):
        """Read newest first, using one indexed lookup per selected device."""
        with self._lock:
            db = self._connection()
            if device_id is None:
                devices = db.execute(
                    SELECT_DEVICE + " WHERE kind IN ('band', 'barn') ORDER BY device_id"
                )
            else:
                devices = [self._device(db, device_id, SELECT_READING)]

            items = []
            for device in devices:
                query = SELECT_READING[device["kind"]]
                params = [device["device_id"]]
                if start is not None:
                    query += " AND received_at >= ? AND received_at < ?"
                    params.extend((start, end))
                query += " ORDER BY received_at DESC, id DESC LIMIT ?"
                params.append(limit)
                rows = db.execute(query, params)
                items.extend(dict(row, source=device["source"]) for row in rows)
            return items
