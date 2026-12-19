"""Contract tests for the Flask backend using isolated, file-backed SQLite."""

import os
import secrets
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.app import create_app


BAND = {
    "device_id": "band-01", "source": "hardware", "animal_id": "cow-01",
    "heart_rate_bpm": 72, "spo2_pct": 97, "contact_temp_c": 37.2,
    "activity": 0, "signal_quality": "good",
}
BARN = {
    "device_id": "barn-01", "source": "hardware", "temperature_c": 0,
    "humidity_pct": 0, "pressure_hpa": 1012.2, "roll_deg": -180, "pitch_deg": None,
}
ROVER = {
    "device_id": "rover-01", "source": "hardware", "mode": "idle",
    "moving": False, "obstacle_cm": None, "target_locked": False,
    "camera_ready": True, "stop_reason": None, "control_id": "ad31cf091ea447f2",
}
SIM_BAND = dict(BAND, source="simulation", device_id="sim-band-99", animal_id="sim-cow-01")
SIM_ROVER = dict(ROVER, source="simulation", device_id="sim-rover-01", control_id=None)
LAN = "http://192.168.50.2:5000"
HISTORY = "/api/readings/history"
LATEST = "/api/readings/latest"
STATUS = "/api/rover/status"
DEVICES = "/api/devices"


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        roles = ("band", "barn", "rover", "simulator", "rover_control")
        self.tokens = {role: secrets.token_urlsafe(32) for role in roles}
        self.env = {f"LMS_{k.upper()}_TOKEN": v for k, v in self.tokens.items()}
        self.env.update(LMS_LAPTOP_URL=LAN, LMS_DB_PATH=str(Path(directory.name) / "test.db"))
        self.restart()

    def restart(self):
        with patch.dict(os.environ, self.env, clear=True):
            app = create_app()
        app.testing = True
        self.client = app.test_client()
        self.db = app.extensions["telemetry"]._db
        self.addCleanup(self.db.close)

    def auth(self, role):
        return {"Authorization": "LMS " + self.tokens[role]}

    def post(self, kind, body, role=None, **kwargs):
        return self.client.post(
            f"/api/telemetry/{kind}", json=body, headers=self.auth(role or kind), **kwargs,
        )

    def success(self, response):
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.get_json()

    def rejected(self, response, status, code):
        self.assertEqual(response.status_code, status, response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.json["error"]["code"], code)
        self.assertTrue(response.json["error"]["message"])

    def get(self, path, **params):
        return self.success(self.client.get(path, query_string=params))

    def test_acknowledgement_and_latest_separate_sources(self):
        self.assertEqual(self.get(DEVICES), {"items": []})
        self.assertEqual(self.get(LATEST), {"items": []})
        self.success(self.post("band", dict(BAND, activity=3)))
        samples = [
            ("band", BAND, "band"), ("barn", BARN, "barn"),
            ("band", SIM_BAND, "simulator"),
            ("barn", dict(BARN, device_id="sim-barn-01", source="simulation"), "simulator"),
        ]
        expected = []
        for kind, body, role in samples:
            receipt = self.success(self.post(kind, body, role))
            stamp = receipt["received_at"]
            self.assertRegex(stamp, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
            self.assertEqual(receipt, {
                "device_id": body["device_id"], "source": body["source"], "received_at": stamp,
            })
            expected.append(dict(body, received_at=stamp))
        self.success(self.post("rover", ROVER))
        self.assertEqual(self.get(LATEST)["items"], expected)
        self.assertEqual(self.get(LATEST, device_id="band-01")["items"], expected[:1])
        self.assertEqual(self.get(HISTORY, device_id="sim-band-99")["items"], expected[2:3])
        devices = self.get(DEVICES)["items"]
        self.assertEqual([d["device_id"] for d in devices], sorted(
            [d["device_id"] for d in expected] + ["rover-01"]
        ))

    def test_missing_measurements_are_null_and_confirm_connectivity(self):
        body = dict(BAND, heart_rate_bpm=None, spo2_pct=None, contact_temp_c=None,
                    activity=None, signal_quality=None)
        receipt = self.success(self.post("band", body))
        self.assertEqual(self.get(LATEST)["items"], [{**body, **receipt}])
        self.assertTrue(self.get(DEVICES)["items"][0]["online"])
        self.assertIsNone(self.db.execute("SELECT activity FROM band_readings").fetchone()[0])
        self.success(self.post("band", dict(body, signal_quality="poor")))
        self.success(self.post("band", dict(BAND, spo2_pct=None)))

    def test_authentication_roles_and_identity(self):
        path = "/api/telemetry/band"
        for value in ("", "LMS invalid", "Bearer " + self.tokens["band"]):
            r = self.client.post(path, headers={"Authorization": value}, json=BAND)
            self.rejected(r, 401, "unauthorized")
            self.assertEqual(r.headers["WWW-Authenticate"], 'LMS realm="lms"')
        for role in ("barn", "rover", "rover_control", "simulator"):
            self.rejected(self.post("band", BAND, role), 403, "forbidden")
        for report, role in [
            (SIM_BAND, "band"), (dict(BAND, device_id="band-02"), "band"),
            (dict(BAND, animal_id="sim-cow-01"), "band"),
            (dict(SIM_BAND, animal_id="cow-01"), "simulator"),
            (dict(SIM_BAND, device_id="sim-band-00"), "simulator"),
            (dict(SIM_BAND, device_id="sim-band-100"), "simulator"),
        ]:
            self.rejected(self.post("band", report, role), 403, "forbidden")
        self.assertEqual(self.get(DEVICES)["items"], [])

    def test_configuration_fails_closed(self):
        self.env["LMS_BAND_TOKEN"] = ""
        self.restart()
        self.rejected(self.post("band", BAND), 401, "unauthorized")
        for key, value in [("LMS_BAND_TOKEN", self.tokens["barn"]), ("LMS_BAND_TOKEN", "short"),
                           ("LMS_SIMULATOR_INTERVAL_S", "0"), ("LMS_SIMULATOR_INTERVAL_S", "nan")]:
            with self.subTest(key=key), patch.dict(os.environ, {**self.env, key: value}, clear=True):
                with self.assertRaises(ValueError):
                    create_app()

    def test_json_syntax_content_type_and_fields(self):
        path = "/api/telemetry/band"
        for body in (b"", b"{", b'{"a":1,"a":2}', b'{"v":{"k":0,"k":1}}',
                     b'{"x":NaN}', b'{"x":Infinity}', b'{"x":1e999}', b'{"x":"\xff"}'):
            r = self.client.post(path, headers=self.auth("band"), data=body,
                                 content_type="application/json")
            self.rejected(r, 400, "invalid_json")
        r = self.client.post(path, headers=self.auth("band"), data="{}", content_type="text/plain")
        self.rejected(r, 415, "unsupported_media_type")
        for body in ([], {}, dict(BAND, received_at="client"), dict(BAND, unexpected=None),
                     {k: v for k, v in BAND.items() if k != "activity"}):
            self.rejected(self.post("band", body), 422, "validation_error")
        self.rejected(self.post("band", BAND, query_string={"x": 1}), 422, "validation_error")

    def test_sensor_type_range_and_quality_checks(self):
        for kind, report, invalid in [
            ("band", BAND, [
                ("activity", -1), ("activity", False), ("heart_rate_bpm", 0),
                ("spo2_pct", 101), ("spo2_pct", 0), ("contact_temp_c", "37"),
                ("animal_id", "UpperCase"), ("animal_id", "a" * 33),
                ("signal_quality", "poor"), ("signal_quality", None),
                ("signal_quality", "unknown"), ("device_id", []), ("source", 1),
            ]),
            ("barn", BARN, [
                ("humidity_pct", -1), ("humidity_pct", 101), ("pressure_hpa", 0),
                ("roll_deg", 180), ("pitch_deg", -181), ("temperature_c", True),
            ]),
        ]:
            for key, value in invalid:
                with self.subTest(field=key, value=value):
                    r = self.post(kind, {**report, key: value})
                    self.rejected(r, 422, "validation_error")
        self.assertEqual(self.get(DEVICES)["items"], [])

    def test_rover_state_rules_and_simulation(self):
        drive = dict(ROVER, mode="manual", control_id=None, moving=True, obstacle_cm=62)
        follow = dict(drive, mode="follow", target_locked=True)
        for body in (dict(ROVER, moving=True), dict(ROVER, mode="emergency_stop"),
                     dict(ROVER, control_id=None), dict(ROVER, control_id="INVALID"),
                     dict(ROVER, stop_reason="emergency_stop"), dict(ROVER, moving=0),
                     dict(drive, obstacle_cm=None), dict(drive, stop_reason="fault"),
                     dict(follow, target_locked=False), dict(follow, camera_ready=False)):
            self.rejected(self.post("rover", body), 422, "validation_error")
        self.rejected(self.post("rover", dict(SIM_ROVER, control_id=ROVER["control_id"]),
                                "simulator"), 422, "validation_error")
        self.success(self.post("rover", drive))
        self.success(self.post("rover", follow))
        emergency = dict(ROVER, mode="emergency_stop", stop_reason="emergency_stop")
        receipt = self.success(self.post("rover", emergency))
        self.success(self.post("rover", SIM_ROVER, "simulator"))
        self.assertEqual(self.get(STATUS, device_id="rover-01"), {
            "status": emergency, "online": True, "received_at": receipt["received_at"],
        })
        self.assertEqual(self.get(STATUS, device_id="sim-rover-01")["status"], SIM_ROVER)

    def test_expiry_boundaries_and_reconnection(self):
        self.env["LMS_SIMULATOR_INTERVAL_S"] = "1.5"
        self.restart()
        with patch("time.monotonic", return_value=100) as now:
            self.success(self.post("band", BAND))
            self.success(self.post("barn", BARN))
            self.success(self.post("rover", ROVER))
            self.success(self.post("rover", SIM_ROVER, "simulator"))
            for end, device in [(103, "rover-01"), (104.5, "sim-rover-01"),
                                (106, "band-01"), (115, "barn-01")]:
                for when, online in [(end - 0.001, True), (end, False)]:
                    now.return_value = when
                    devices = {r["device_id"]: r for r in self.get(DEVICES)["items"]}
                    self.assertEqual(devices[device]["online"], online)
                    if "rover" in device:
                        self.assertEqual(self.get(STATUS, device_id=device)["online"], online)
            self.assertEqual(self.get(STATUS, device_id="rover-01")["status"], ROVER)
            self.assertEqual(len(self.get(LATEST)["items"]), 2)
            self.assertEqual(self.get("/api/health"), {"status": "ok"})
            self.success(self.post("band", BAND))
            self.assertEqual([d["device_id"] for d in self.get(DEVICES)["items"] if d["online"]],
                             ["band-01"])

    def test_restart_keeps_history_and_discards_live_state(self):
        ack = self.success(self.post("band", BAND))
        self.success(self.post("rover", ROVER))
        self.db.close()
        self.restart()
        devices = self.get(DEVICES)["items"]
        self.assertEqual(len(devices), 2)
        self.assertFalse(any(d["online"] for d in devices))
        self.assertEqual(devices[0]["last_seen_at"], ack["received_at"])
        self.assertEqual(self.get(HISTORY, device_id="band-01")["items"], [{**BAND, **ack}])
        self.assertEqual(self.get(STATUS, device_id="rover-01"),
                         {"online": False, "received_at": None, "status": None})

    def test_history_boundaries_default_hour_and_tie_order(self):
        start = "2026-12-19T12:00:00.000Z"
        end = "2026-12-19T13:00:00.000Z"

        def history(**params):
            return self.get(HISTORY, device_id="band-01", **params)["items"]

        with patch("backend.app.datetime", wraps=datetime) as clock:
            for activity, hour in enumerate((11, 12, 12, 13)):
                clock.now.return_value = datetime(2026, 12, 19, hour, tzinfo=timezone.utc)
                self.success(self.post("band", dict(BAND, activity=activity)))
            items = history()
        self.assertEqual([r["activity"] for r in items], [2, 1])
        self.assertEqual(history(**{"from": start, "to": end}), items)
        self.assertEqual(history(to=end, limit="001"), items[:1])
        self.assertEqual(history(to="2026-12-18T12:00:00.000Z"), [])
        self.assertEqual(self.get(LATEST)["items"][0]["activity"], 3)
        day = {"from": "2026-12-18T13:00:00.000Z", "to": end, "limit": 500}
        self.assertEqual(len(history(**day)), 3)

    def test_history_default_limit_and_latest_tie_break(self):
        with patch("backend.app.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
            for n in range(101):
                self.success(self.post("barn", dict(BARN, temperature_c=n)))
        items = self.get(HISTORY, device_id="barn-01", to="2026-12-19T12:00:00.001Z")["items"]
        self.assertEqual([r["temperature_c"] for r in items], list(range(100, 0, -1)))
        self.assertEqual(self.get(LATEST)["items"], items[:1])

    def test_invalid_queries_and_device_kinds(self):
        self.success(self.post("barn", BARN))
        self.success(self.post("rover", ROVER))
        for route in (STATUS, LATEST, HISTORY):
            self.rejected(self.client.get(route + "?device_id=band-01"), 404, "not_found")
            wrong_kind = "barn-01" if route == STATUS else "rover-01"
            self.rejected(self.client.get(route + "?device_id=" + wrong_kind), 422, "validation_error")
            for query in ("?device_id=", "?device_id=barn-01&device_id=barn-01"):
                self.rejected(self.client.get(route + query), 422, "validation_error")
        for route in (STATUS, HISTORY):
            self.rejected(self.client.get(route), 422, "validation_error")
        for route in (DEVICES, LATEST, HISTORY, STATUS, "/api/health"):
            self.rejected(self.client.get(route + "?extra=1"), 422, "validation_error")
            self.rejected(self.client.get(route, data=b"{}"), 422, "validation_error")

    def test_invalid_history_windows_and_limits(self):
        base = {"device_id": "barn-01", "to": "2026-12-19T12:00:00.000Z"}
        for field, values in [
            ("from", [base["to"], "2026-12-18T11:59:59.999Z", "2026-12-19T13:00:00.000Z"]),
            ("to", ["2026-12-19T12:00:00Z", "2026-02-30T12:00:00.000Z",
                    "2026-12-19T12:00:00.000+00:00", "0001-01-01T00:00:00.000Z"]),
            ("limit", ["-1", "0", "501", "1.0", "１", " 1", "+1", ""]),
        ]:
            for value in values:
                with self.subTest(field=field, value=value):
                    r = self.client.get(HISTORY, query_string={**base, field: value})
                    self.rejected(r, 422, "validation_error")

    def test_network_scope_and_http_errors(self):
        remote = {"base_url": LAN, "environ_overrides": {"REMOTE_ADDR": "192.168.50.3"}}
        self.success(self.post("band", BAND, **remote))
        self.success(self.client.get("/api/health", **remote))
        for path in (DEVICES, LATEST, HISTORY, STATUS):
            r = self.client.get(path, **remote, headers={"X-Forwarded-For": "127.0.0.1"})
            self.rejected(r, 403, "forbidden")
        for header in ({"Host": "foreign.invalid"}, {"Origin": "http://foreign.invalid"}):
            self.rejected(self.client.get(DEVICES, headers=header), 403, "forbidden")
        self.rejected(self.client.get("/api/unknown"), 404, "not_found")
        r = self.client.get("/api/telemetry/band")
        self.rejected(r, 405, "method_not_allowed")
        self.assertEqual(set(r.allow), {"POST"})

    def test_failed_insert_rolls_back_registration_and_freshness(self):
        with patch("time.monotonic", return_value=10) as now:
            ack = self.success(self.post("band", BAND))
            self.db.execute("""
                CREATE TRIGGER reject_insert BEFORE INSERT ON band_readings
                BEGIN SELECT RAISE(ABORT, 'private error'); END
            """)
            now.return_value = 16
            for body, role in [(dict(BAND, activity=7), "band"), (SIM_BAND, "simulator")]:
                r = self.post("band", body, role)
                self.rejected(r, 503, "storage_unavailable")
                self.assertNotIn(b"private error", r.data)
            self.assertEqual(self.get(DEVICES)["items"], [{
                "device_id": "band-01", "kind": "band", "source": "hardware",
                "online": False, "last_seen_at": ack["received_at"],
            }])
            self.assertEqual(self.get(HISTORY, device_id="band-01")["items"], [{**BAND, **ack}])

    def test_storage_failure_keeps_rover_snapshot_and_reports_unavailable(self):
        self.success(self.post("rover", ROVER))
        before = self.get(STATUS, device_id="rover-01")
        self.db.execute("PRAGMA query_only = ON")
        self.rejected(self.client.get("/api/health"), 503, "storage_unavailable")
        r = self.post("rover", dict(ROVER, obstacle_cm=150))
        self.rejected(r, 503, "storage_unavailable")
        self.db.execute("PRAGMA query_only = OFF")
        self.assertEqual(self.get(STATUS, device_id="rover-01"), before)
        self.assertEqual(self.get("/api/health"), {"status": "ok"})
        self.db.execute("DROP TABLE devices")
        for route in (DEVICES, "/api/health"):
            self.rejected(self.client.get(route), 503, "storage_unavailable")
