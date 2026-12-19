"""Durable telemetry history and per-process device state."""

import sqlite3
from threading import Lock
from weakref import finalize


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


class TelemetryStore:
    def __init__(self, path):
        self.path = path
        self._db = None
        # One laptop process. Serialize database access and publication of live state.
        self._lock = Lock()
        self.last_seen = {}
        self.rover_status = {}

    def _connection(self):
        if self._db is None:
            db = sqlite3.connect(self.path, timeout=1, check_same_thread=False)
            try:
                db.execute("PRAGMA foreign_keys = ON")
                db.executescript(SCHEMA)
            except sqlite3.Error:
                db.close()
                raise
            finalize(self, db.close)
            self._db = db
        return self._db

    def ready(self):
        with self._lock:
            try:
                db = self._connection()
                db.execute("SELECT 1 FROM devices LIMIT 1").fetchone()
                db.execute("SELECT 1 FROM band_readings LIMIT 0")
                db.execute("SELECT 1 FROM barn_readings LIMIT 0")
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
            with self._connection() as db:
                if latest and db.execute(REGISTER, values).rowcount != 1:
                    raise sqlite3.DatabaseError("Device registration failed")
                if kind != "rover" and db.execute(INSERT_READING[kind], values).rowcount != 1:
                    raise sqlite3.DatabaseError("Reading was not inserted")

            # The transaction has committed. Never restore freshness from disk.
            if latest:
                self.last_seen[device_id] = received_tick
                if kind == "rover":
                    self.rover_status[device_id] = (received_at, report.copy())
