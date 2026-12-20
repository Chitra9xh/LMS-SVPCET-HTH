"""Rule decisions and alert transitions through the laptop's real SQLite store."""

import os
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from unittest.mock import patch

from backend.anomaly import HealthConfig, HealthDetector, HeatThresholds, calculate_thi
from backend.app import create_app
from backend.database import HEALTH_COOLDOWN_S
from backend.tests.test_telemetry import BAND, BARN, LAN, ROVER, SIM_BAND
from simulator.simulate import readings


ALERTS = "/api/alerts"
HOT = dict(BARN, temperature_c=30, humidity_pct=60)
WARM = dict(BAND, contact_temp_c=39.4)
QUIET = dict(BAND, activity=0.08)


class RuleTests(unittest.TestCase):
    def test_window_and_persistence_are_configurable(self):
        config = HealthConfig(window=3, warmup=6, persistence=2)
        detector = HealthDetector(config)
        for tick in range(6):
            self.assertEqual(detector.evaluate(BAND, tick), {})
        for tick in (6, 7):
            self.assertNotIn("elevated_contact_temp", detector.evaluate(WARM, tick))
        self.assertTrue(detector.evaluate(WARM, 8)["elevated_contact_temp"])
        for options in ({"window": 4}, {"warmup": 2}, {"persistence": 0}):
            with self.assertRaises(ValueError):
                HealthConfig(**options)

    def test_zero_baseline_and_bad_pulse_do_not_produce_ratio_or_pulse_alerts(self):
        detector = HealthDetector()
        for tick in range(25):
            report = BAND if tick < 10 else dict(BAND, activity=0.001, heart_rate_bpm=150,
                                                 signal_quality="poor" if tick % 2 else None)
            result = detector.evaluate(report, tick)
            self.assertFalse(any(result.values()))
            self.assertNotIn("unusual_heart_rate", result)
        for tick in range(25, 33):
            result = detector.evaluate(dict(BAND, heart_rate_bpm=40), tick)
        self.assertTrue(result["unusual_heart_rate"])

    def test_shared_shift_is_inconclusive_until_peers_are_stale(self):
        detector = HealthDetector()
        peers = [dict(SIM_BAND, animal_id=f"sim-cow-0{i}", device_id=f"sim-band-0{i}")
                 for i in range(1, 4)]
        for tick in range(22):
            for report in peers:
                result = detector.evaluate(dict(report, heart_rate_bpm=72 if tick < 10 else 102), tick)
                self.assertFalse(result.get("unusual_heart_rate"))
        for tick in range(22, 30):
            result = detector.evaluate(dict(peers[0], heart_rate_bpm=102), tick)
        self.assertTrue(result["unusual_heart_rate"])

    def test_controlled_heat_boundaries_and_source_isolation(self):
        self.assertAlmostEqual(calculate_thi(30, 60), 79.84)
        self.assertAlmostEqual(calculate_thi(25, 0), 66.55)
        self.assertIsNone(calculate_thi(None, 60))
        self.assertIsNone(calculate_thi(30, None))
        with self.assertRaises(ValueError):
            HeatThresholds(clear=72)
        rules = HeatThresholds()
        for target, risk in [(71.999, None), (72, "mild"), (79, "moderate"), (89, "severe")]:
            report = dict(BARN, humidity_pct=100, temperature_c=(target - 32) / 1.8)
            self.assertEqual(rules.evaluate(report, set()).risk, risk)
        at_clear = dict(BARN, humidity_pct=100, temperature_c=38 / 1.8)
        self.assertTrue(rules.evaluate(at_clear, {("hardware", "barn-01")}).active)
        self.assertFalse(rules.evaluate(at_clear, {("simulation", "sim-barn-01")}).active)


class AlertTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = {f"LMS_{name}_TOKEN": secrets.token_urlsafe(32)
                    for name in ("BAND", "BARN", "ROVER", "SIMULATOR")}
        self.env.update(LMS_DB_PATH=str(Path(tmp.name) / "test.db"), LMS_LAPTOP_URL=LAN,
                        LMS_SIMULATOR_INTERVAL_S="1.5")
        self.clock = self.enterContext(patch("time.monotonic", return_value=100.0))
        self.start_app()

    def start_app(self):
        with patch.dict(os.environ, self.env, clear=True):
            self.app = create_app()
        self.app.testing = True
        self.client = self.app.test_client()
        self.store = self.app.extensions["telemetry"]
        self.db = self.store._db
        self.addCleanup(self.db.close)

    def post(self, kind, report, status=200):
        self.clock.return_value += 0.1
        role = "SIMULATOR" if report["source"] == "simulation" else kind.upper()
        headers = {"Authorization": "LMS " + self.env[f"LMS_{role}_TOKEN"]}
        response = self.client.post("/api/telemetry/" + kind, json=report, headers=headers)
        self.assertEqual(response.status_code, status, response.data)
        return response.json

    def band(self, report, count):
        for _ in range(count):
            self.post("band", report)

    def alerts(self, **filters):
        response = self.client.get(ALERTS, query_string=filters)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(set(response.json), {"items"})
        return response.json["items"]

    def test_stable_spike_and_persistent_simulator_scenarios(self):
        self.band(BAND, 15)
        self.band(dict(WARM, heart_rate_bpm=160, activity=1.2), 1)
        self.band(BAND, 12)
        self.assertEqual(self.alerts(), [])
        for scenario, expected in [
            ("normal", None), ("missing", None), ("poor-signal", None),
            ("high-temperature", "elevated_contact_temp"), ("high-heart-rate", "unusual_heart_rate"),
            ("low-activity", "low_activity"), ("high-activity", "high_activity"),
        ]:
            with self.subTest(scenario=scenario):
                # Only device 01 receives the event. Give each trace a fresh baseline.
                self.env["LMS_DB_PATH"] = ":memory:"
                self.start_app()
                for report in islice(readings("band", 1, 42, scenario), 36):
                    self.post("band", report)
                rows = self.alerts(device_id=report["device_id"])
                self.assertEqual([a["kind"] for a in rows], [expected] if expected else [])
                if expected:
                    self.assertEqual(rows[0]["animal_id"], report["animal_id"])
                    self.assertEqual(rows[0]["state"], "active")
                    self.assertEqual(rows[0]["source"], "simulation")
        for barn in islice(readings("barn", 1, 42, "heat-stress"), 24):
            self.post("barn", barn)
        heat, = self.alerts(device_id=barn["device_id"])
        self.assertEqual(heat["kind"], "heat_stress")
        self.assertIn("THI", heat["message"])

    def test_persistent_drop_to_zero_and_cooldown(self):
        self.band(QUIET, 12)
        self.band(BAND, 8)
        first, = self.alerts()
        self.assertEqual(first["kind"], "low_activity")
        self.band(dict(BAND, activity=None), 9)
        self.assertEqual(self.alerts(), [first])
        self.band(QUIET, 7)
        resolved, = self.alerts(state="resolved")
        self.assertEqual(first["id"], resolved["id"])
        self.assertIsNotNone(resolved["resolved_at"])
        self.band(BAND, 8)
        self.assertEqual(self.alerts(state="active"), [])
        self.clock.return_value += HEALTH_COOLDOWN_S
        self.band(BAND, 9)
        second, = self.alerts(state="active")
        self.assertGreater(second["id"], first["id"])

    def test_missing_values_and_different_identities_cannot_resolve(self):
        self.band(BAND, 12)
        self.band(dict(WARM, heart_rate_bpm=105), 12)
        expected = self.alerts()
        self.assertEqual({a["kind"] for a in expected}, {"elevated_contact_temp", "unusual_heart_rate"})
        for quality in ("poor", None):
            self.band(dict(BAND, contact_temp_c=None, heart_rate_bpm=None, spo2_pct=None,
                           signal_quality=quality), 10)
        self.band(dict(BAND, animal_id="cow-02"), 13)
        self.band(SIM_BAND, 13)
        self.assertEqual(self.alerts(), expected)
        self.band(BAND, 10)
        self.assertEqual(len(self.alerts(state="resolved")), 2)

    def test_heat_hysteresis_preserves_identity_until_valid_cooling(self):
        self.post("barn", HOT)
        first, = self.alerts()
        self.assertEqual(set(first), {"id", "source", "device_id", "animal_id", "kind", "state",
                                     "message", "opened_at", "resolved_at"})
        self.assertIsNone(first["animal_id"])
        self.assertIsNone(first["resolved_at"])
        self.assertIn("79.8", first["message"])
        self.post("barn", dict(HOT, temperature_c=40))
        raised, = self.alerts()
        self.assertIn("Severe", raised["message"])
        self.post("barn", dict(HOT, humidity_pct=None))
        self.assertEqual(self.alerts(), [raised])
        self.post("barn", dict(BARN, temperature_c=25, humidity_pct=50))
        held, = self.alerts()
        self.assertEqual(held["id"], first["id"])
        self.post("barn", BARN)
        self.assertEqual(self.alerts(state="resolved")[0]["id"], first["id"])
        self.assertEqual(self.alerts(state="active"), [])

    def test_silence_repeated_polls_and_null_only_reconnection(self):
        for kind, report in [("band", BAND), ("barn", BARN), ("rover", ROVER), ("band", SIM_BAND)]:
            self.post(kind, report)
        self.clock.return_value += 15
        with ThreadPoolExecutor(max_workers=4) as pool:
            snapshots = list(pool.map(lambda _: self.store.alerts(), range(12)))
        self.assertTrue(all(rows == snapshots[0] for rows in snapshots))
        self.assertEqual(len(snapshots[0]), 4)
        self.assertEqual({a["kind"] for a in snapshots[0]}, {"device_offline"})
        self.post("barn", dict.fromkeys(BARN) | {"source": "hardware", "device_id": "barn-01"})
        recovered, = self.alerts(state="resolved")
        self.assertEqual(recovered["device_id"], "barn-01")
        self.assertEqual(len(self.alerts(state="active")), 3)

    def test_restart_preserves_history_and_open_baseline_without_connectivity(self):
        self.band(BAND, 12)
        self.band(WARM, 15)
        first, = self.alerts()
        self.db.close()
        self.start_app()
        self.assertFalse(self.store.devices()[0]["online"])
        self.assertEqual(len(self.alerts(state="active")), 2)
        self.band(WARM, 25)
        self.assertEqual(self.alerts(state="active"), [first])
        self.band(BAND, 8)
        self.assertEqual(len(self.alerts(state="resolved")), 2)
        self.db.close()
        self.start_app()
        self.band(BAND, 12)
        self.band(WARM, 12)
        self.assertEqual(self.alerts(state="active"), [])
        self.assertEqual(len(self.alerts()), 2)

    def test_upgrade_keeps_existing_telemetry(self):
        self.post("band", BAND)
        self.post("barn", BARN)
        before = self.store.readings()
        # Recreate the previous schema in this disposable database.
        self.db.execute("DROP TABLE alerts")
        self.db.close()
        self.start_app()
        self.assertEqual(self.store.readings(), before)
        self.assertEqual(len(self.alerts(state="active")), 2)

    def test_simultaneous_heat_reports_keep_one_episode(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            def submit(i):
                stamp = f"2026-12-20T00:00:00.{i:03d}Z"
                self.store.save("barn", HOT, stamp, 90 + i)

            list(pool.map(submit, reversed(range(10))))
        event, = self.alerts()
        self.assertEqual(event["kind"], "heat_stress")
        self.assertEqual(self.store.last_seen["barn-01"], 99)
        self.assertEqual(len(self.store.readings("barn-01", limit=10)), 10)

    def test_failed_alert_insert_rolls_back_reading_and_detector(self):
        self.band(BAND, 10)
        self.band(WARM, 4)
        before = self.store.devices()
        self.db.execute("""CREATE TRIGGER fail BEFORE INSERT ON alerts
                           BEGIN SELECT RAISE(ABORT, 'private error'); END""")
        error = self.post("band", WARM, 503)
        self.assertEqual(error["error"]["code"], "storage_unavailable")
        self.assertEqual(self.store.devices(), before)
        self.assertEqual(len(self.store.readings("band-01", limit=99)), 14)
        self.assertEqual(self.alerts(), [])
        self.db.execute("DROP TRIGGER fail")
        self.band(WARM, 1)
        self.assertEqual(self.alerts()[0]["kind"], "elevated_contact_temp")

    def test_rejected_and_late_reports_do_not_change_decisions(self):
        self.band(BAND, 10)
        for _ in range(8):
            self.post("band", dict(WARM, activity=-1), 422)
            self.store.save("band", WARM, "2000-01-01T00:00:00.000Z", 80)
        self.band(WARM, 4)
        self.assertEqual(self.alerts(), [])
        self.band(WARM, 1)
        self.assertEqual(self.alerts()[0]["kind"], "elevated_contact_temp")

    def test_failed_poll_and_failed_recovery_are_atomic(self):
        self.post("barn", BARN)
        self.clock.return_value += 16
        self.db.execute("PRAGMA query_only = ON")
        self.assertEqual(self.client.get(ALERTS).status_code, 503)
        self.db.execute("PRAGMA query_only = OFF")
        offline, = self.alerts()
        self.db.execute("""CREATE TRIGGER fail BEFORE UPDATE ON alerts
                           BEGIN SELECT RAISE(ABORT, 'private error'); END""")
        self.post("barn", HOT, 503)
        self.assertEqual(self.alerts(), [offline])
        self.assertFalse(self.store.devices()[0]["online"])

    def test_filters_default_limit_and_tie_order(self):
        with patch("backend.app.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 20, tzinfo=timezone.utc)
            for n in range(1, 55):
                # Tie both clocks so the first stations cannot expire during setup.
                self.clock.return_value = 100.0
                self.post("barn", dict(HOT, source="simulation", device_id=f"sim-barn-{n:02d}"))
        self.assertEqual(len(self.alerts()), 50)
        rows = self.alerts(limit="0100", state="active")
        self.assertEqual([a["id"] for a in rows], list(range(54, 0, -1)))
        self.assertEqual(self.alerts(device_id="sim-barn-02", limit=1), [rows[-2]])

    def test_alert_query_validation_and_access(self):
        for query in ("state=pending", "state=active&state=resolved", "limit=0", "limit=101",
                      "limit=-1", "limit=1.5", "limit=+2", "device_id=", "source=hardware"):
            self.assertEqual(self.client.get(ALERTS + "?" + query).status_code, 422)
        self.assertEqual(self.client.get(ALERTS, data=b"{}").status_code, 422)
        self.assertEqual(self.client.get(ALERTS + "?device_id=unknown").status_code, 404)
        self.assertEqual(self.client.get(ALERTS, headers={"Origin": "https://foreign.invalid"}).status_code, 403)
        remote = {"base_url": LAN, "environ_overrides": {"REMOTE_ADDR": "192.168.50.3"}}
        self.assertEqual(self.client.get(ALERTS, **remote).status_code, 403)
