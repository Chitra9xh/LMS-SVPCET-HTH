"""Deterministic virtual device traces and compatibility with the laptop API."""

import os
import secrets
import tempfile
import unittest
from itertools import islice
from pathlib import Path
from unittest.mock import patch

from backend.app import create_app
from simulator.simulate import readings, rover_reports


def trace(kind, scenario="normal", number=1, seed=42):
    return list(islice(readings(kind, number, seed, scenario), 32))


class ScenarioTests(unittest.TestCase):
    def test_streams_are_repeatable_and_independent(self):
        first = trace("band")
        self.assertEqual(first, trace("band"))
        for other in (trace("band", seed=7), trace("band", number=2)):
            self.assertNotEqual([r["activity"] for r in first], [r["activity"] for r in other])
        for kind in ("band", "barn"):
            last = trace(kind, number=99)[0]
            self.assertEqual(last["device_id"], f"sim-{kind}-99")
            self.assertEqual(last["source"], "simulation")
            self.assertNotIn("received_at", last)
        self.assertEqual(trace("band", number=99)[0]["animal_id"], "sim-cow-99")

    def test_numeric_changes_ramp_up_and_persist(self):
        for scenario, kind, field, offset in (
            ("high-temperature", "band", "contact_temp_c", 2.5),
            ("high-heart-rate", "band", "heart_rate_bpm", 35),
            ("heat-stress", "barn", "temperature_c", 13),
            ("heat-stress", "barn", "humidity_pct", 22),
        ):
            with self.subTest(scenario=scenario, field=field):
                normal = trace(kind)
                changed = trace(kind, scenario)
                self.assertEqual(changed[:10], normal[:10])
                self.assertEqual(changed, trace(kind, scenario))
                self.assertEqual(trace(kind, scenario, 2), trace(kind, number=2))
                for i in range(10, len(changed)):
                    difference = changed[i][field] - normal[i][field]
                    self.assertAlmostEqual(difference, offset * min(1, (i - 9) / 6), delta=0.051)

    def test_activity_changes_relative_to_baseline(self):
        normal = trace("band")
        for scenario, factor in (("low-activity", 0.1), ("high-activity", 3.5)):
            changed = trace("band", scenario)
            self.assertEqual(changed[:10], normal[:10])
            for i in range(10, len(changed)):
                scale = 1 + (factor - 1) * min(1, (i - 9) / 6)
                self.assertAlmostEqual(changed[i]["activity"], normal[i]["activity"] * scale, delta=0.00051)
                self.assertEqual(changed[i]["contact_temp_c"], normal[i]["contact_temp_c"])

    def test_poor_signal_only_removes_pulse_measurements(self):
        normal = trace("band")
        poor = trace("band", "poor-signal")
        self.assertEqual(poor[:10], normal[:10])
        for i in range(10, len(poor)):
            expected = dict(normal[i], signal_quality="poor", heart_rate_bpm=None, spo2_pct=None)
            self.assertEqual(poor[i], expected)


class SimulatorAPITests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        token = secrets.token_urlsafe(32)
        env = {"LMS_DB_PATH": str(Path(directory.name) / "sim.db"), "LMS_SIMULATOR_TOKEN": token}
        with patch.dict(os.environ, env, clear=True):
            app = create_app()
        app.testing = True
        self.addCleanup(app.extensions["telemetry"]._db.close)
        self.client = app.test_client()
        self.headers = {"Authorization": "LMS " + token}

    def send(self, kind, report):
        response = self.client.post("/api/telemetry/" + kind, json=report, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json["device_id"], report["device_id"])
        self.assertEqual(response.json["source"], "simulation")
        self.assertIn("received_at", response.json)

    def test_laptop_accepts_normal_and_changed_measurements(self):
        for kind in ("band", "barn"):
            self.send(kind, trace(kind, number=99)[0])
        for scenario in (
            "high-temperature", "high-heart-rate", "low-activity", "high-activity", "poor-signal",
        ):
            self.send("band", trace("band", scenario)[-1])
        self.send("barn", trace("barn", "heat-stress")[-1])

    def test_null_reports_keep_devices_online(self):
        for kind in ("band", "barn"):
            self.send(kind, trace(kind, "missing")[10])
        devices = self.client.get("/api/devices").json["items"]
        self.assertEqual(len(devices), 2)
        self.assertTrue(all(device["online"] for device in devices))
        band, barn = self.client.get("/api/readings/latest").json["items"]
        for field in ("heart_rate_bpm", "spo2_pct", "contact_temp_c", "activity", "signal_quality"):
            self.assertIsNone(band[field])
        for field in ("temperature_c", "humidity_pct", "pressure_hpa", "roll_deg", "pitch_deg"):
            self.assertIsNone(barn[field])

    def test_silence_expires_then_fresh_sample_reconnects(self):
        samples = trace("band", "reconnect")
        normal = trace("band")
        self.assertEqual(samples, normal[:10] + [None] * 6 + normal[16:])
        self.assertEqual(trace("band", "disconnect"), normal[:10] + [None] * 22)
        with patch("time.monotonic") as clock:
            for step in range(9, 17):
                clock.return_value = 100 + step * 2
                if samples[step] is not None:
                    self.send("band", samples[step])
                device = self.client.get("/api/devices").json["items"][0]
                self.assertEqual(device["online"], step < 12 or step == 16)
        history = self.client.get("/api/readings/history?device_id=sim-band-01").json["items"]
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["activity"], normal[16]["activity"])

    def test_rover_status_is_read_only_and_emergency_stays_latched(self):
        for scenario, stopped in (("normal", "idle"), ("rover-emergency", "emergency_stop")):
            expected = ["idle"] * 3 + ["manual"] * 4 + [stopped] * 5
            for mode, report in zip(expected, rover_reports(scenario)):
                self.send("rover", report)
                self.assertEqual(report["mode"], mode)
                self.assertEqual(report["moving"], mode == "manual")
                self.assertIsNone(report["control_id"])
                self.assertFalse(report["camera_ready"])
                self.assertFalse(report["target_locked"])
            status = self.client.get("/api/rover/status?device_id=sim-rover-01").json
            self.assertEqual(status["status"], report)
