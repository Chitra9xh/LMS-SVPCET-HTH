"""Run from the repository root with: python -m unittest discover -s barn"""

import json
import logging
import math
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch

import sensors
import station

logging.disable(logging.CRITICAL)

TOKEN = "test-only-token-00000000000000000000"

NOTHING = dict.fromkeys(
    ("temperature_c", "humidity_pct", "pressure_hpa", "roll_deg", "pitch_deg")
)


class FakeSenseHat:
    """The parts of the Sense HAT library used by the station."""

    def __init__(self):
        self.humidity = (1, 64.04, 1, 28.46)
        self.pressure = (1, 1008.24, 1, 30.0)
        self.accel = {"x": 0.0, "y": 0.0, "z": 1.0}
        self.set_pixels = Mock()
        self._init_humidity = Mock()
        self._init_pressure = Mock()
        self._humidity = Mock(humidityRead=lambda: self.humidity)
        self._pressure = Mock(pressureRead=lambda: self.pressure)

    def _get_raw_data(self, valid_key, data_key):
        assert (valid_key, data_key) == ("accelValid", "accel")
        return self.accel

    def tilt(self, roll, pitch, g=1.0):
        roll, pitch = math.radians(roll), math.radians(pitch)
        self.accel = {
            "x": -g * math.sin(pitch),
            "y": g * math.cos(pitch) * math.sin(roll),
            "z": g * math.cos(pitch) * math.cos(roll),
        }


class SensorTest(unittest.TestCase):
    def setUp(self):
        self.sense = FakeSenseHat()

    def read(self):
        return sensors.read_measurements(self.sense)

    def test_reads_every_measurement(self):
        self.assertEqual(
            self.read(),
            {"temperature_c": 28.5, "humidity_pct": 64.0, "pressure_hpa": 1008.2,
             "roll_deg": 0.0, "pitch_deg": 0.0},
        )

    def test_keeps_real_zeros_but_not_failed_reads(self):
        self.sense.humidity = (1, 0.0, 1, 0.0)
        readings = self.read()
        self.assertEqual((readings["temperature_c"], readings["humidity_pct"]), (0, 0))
        self.sense.humidity = self.sense.pressure = (0, 0.0, 0, 0.0)
        self.sense.accel = None
        self.assertEqual(self.read(), NOTHING)

    def test_validates_each_measurement_separately(self):
        self.sense.humidity = (1, 100.4, 1, -5.0)
        readings = self.read()
        self.assertIsNone(readings["humidity_pct"])
        self.assertEqual(readings["temperature_c"], -5.0)
        for value in (math.nan, math.inf, 0.0, 1300.0):
            self.sense.pressure = (1, value, 1, 30.0)
            self.assertIsNone(self.read()["pressure_hpa"], value)

    def test_one_failed_sensor_does_not_hide_the_others(self):
        self.sense._init_pressure.side_effect = OSError("Pressure Init Failed")
        readings = self.read()
        self.assertIsNone(readings["pressure_hpa"])
        self.assertEqual(readings["temperature_c"], 28.5)
        self.assertEqual(readings["roll_deg"], 0.0)

    def test_tilt_direction_and_range(self):
        for roll, pitch in ((-2.1, 5.0), (90, 0), (-170, -30), (0, -89)):
            self.sense.tilt(roll, pitch)
            readings = self.read()
            self.assertAlmostEqual(readings["roll_deg"], roll, places=1)
            self.assertAlmostEqual(readings["pitch_deg"], pitch, places=1)
        self.sense.tilt(180, 0)
        self.assertEqual(self.read()["roll_deg"], -180.0)

    def test_tilt_is_unavailable_while_accelerating(self):
        self.sense.tilt(10, 10, g=1.5)
        readings = self.read()
        self.assertIsNone(readings["roll_deg"])
        self.assertIsNone(readings["pitch_deg"])

    def test_normalizes_angles(self):
        for raw, expected in (
            (0, 0), (180, -180), (-180, -180), (359, -1), (179.99, -180), (190, -170),
        ):
            self.assertEqual(sensors.normalize_angle(raw), expected, raw)

    def test_missing_hat_reports_nothing(self):
        module = Mock(SenseHat=Mock(side_effect=OSError("no device")))
        with patch.dict(sys.modules, sense_hat=module):
            self.assertIsNone(sensors.open_sense_hat())
        self.assertEqual(sensors.read_measurements(None), NOTHING)


class LaptopHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, dict(self.headers), json.loads(body)))
        self.send_response(self.server.reply)
        self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers), None))
        self.send_error(404)

    def log_message(self, *args):
        pass


class TransmissionTest(unittest.TestCase):
    def setUp(self):
        self.laptop = HTTPServer(("127.0.0.1", 0), LaptopHandler)
        self.laptop.requests, self.laptop.reply = [], 200
        self.url = f"http://127.0.0.1:{self.laptop.server_port}"
        thread = threading.Thread(target=self.laptop.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.laptop.server_close)
        self.addCleanup(self.laptop.shutdown)

    def test_sends_the_documented_report(self):
        readings = {**NOTHING, "temperature_c": 0.0, "roll_deg": -2.1}
        self.assertIsNone(station.send_report(self.url, TOKEN, readings))
        [(path, headers, body)] = self.laptop.requests
        self.assertEqual(path, "/api/telemetry/barn")
        self.assertEqual(headers["Authorization"], f"LMS {TOKEN}")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(
            body,
            {"device_id": "barn-01", "source": "hardware", "temperature_c": 0.0,
             "humidity_pct": None, "pressure_hpa": None, "roll_deg": -2.1,
             "pitch_deg": None},
        )

    def test_rejections_and_redirects_are_sent_once(self):
        for reply in (302, 307, 401, 422, 503):
            self.laptop.requests.clear()
            self.laptop.reply = reply
            problem = station.send_report(self.url, TOKEN, NOTHING)
            self.assertEqual(problem, f"HTTP {reply}")
            self.assertEqual(len(self.laptop.requests), 1)

    def test_unresponsive_laptop_times_out(self):
        silent = HTTPServer(("127.0.0.1", 0), LaptopHandler)  # Never replies.
        self.addCleanup(silent.server_close)
        with patch.object(station, "HTTP_TIMEOUT_S", 0.1):
            url = f"http://127.0.0.1:{silent.server_port}"
            self.assertIsNotNone(station.send_report(url, TOKEN, NOTHING))


class StationTest(unittest.TestCase):
    def run_station(self, results, sense, clock=lambda: 0.0):
        """Run one loop per result, then interrupt the station."""
        self.sent = []

        def send(url, token, readings):
            self.sent.append(readings)
            sense.humidity = (1, 50.0, 1, 20.0 + len(self.sent))
            return results[len(self.sent) - 1]

        waits = Mock(side_effect=[None] * (len(results) - 1) + [KeyboardInterrupt])
        with (
            patch.object(station, "open_sense_hat", return_value=sense),
            patch.object(station, "send_report", send),
            patch.object(station.time, "monotonic", clock),
            patch.object(station.time, "sleep", waits),
            self.assertRaises(KeyboardInterrupt),
        ):
            station.run("http://laptop", TOKEN)
        colours = [call.args[0][27] for call in sense.set_pixels.call_args_list]
        return colours, [call.args[0] for call in waits.call_args_list]

    def test_recovers_with_fresh_readings_and_clears_leds(self):
        colours, _ = self.run_station([None, "timed out", None], FakeSenseHat())
        self.assertEqual([r["temperature_c"] for r in self.sent], [28.5, 21.0, 22.0])
        names = ("starting", "ok", "laptop unavailable", "ok")
        self.assertEqual(
            colours, [station.STATUS_COLOURS[name] for name in names] + [station.OFF]
        )

    def test_shows_missing_readings_and_survives_led_failure(self):
        sense = FakeSenseHat()
        sense.accel = None
        colours, _ = self.run_station([None], sense)
        self.assertIn(station.STATUS_COLOURS["readings missing"], colours)
        sense.set_pixels.side_effect = OSError("framebuffer")
        self.run_station([None, None], sense)
        self.assertEqual(len(self.sent), 2)

    def test_keeps_the_interval_and_skips_missed_reports(self):
        # Start at 0, finish the first report at 1 s and the second at 20 s.
        clock = Mock(side_effect=[0, 1, 1, 20, 20])
        _, waits = self.run_station([None, None], FakeSenseHat(), clock)
        self.assertEqual(waits, [4, 0])

    def test_settings(self):
        def load(url, token=TOKEN):
            with patch.dict(os.environ, LMS_LAPTOP_URL=url, LMS_BARN_TOKEN=token):
                return station.load_settings()

        self.assertEqual(load("http://10.0.0.2:5000"), ("http://10.0.0.2:5000", TOKEN))
        for url in ("", "10.0.0.2:5000", "http://", "http://10.0.0.2:5000/",
                    "http://10.0.0.2:port", "http://user:pass@10.0.0.2"):
            with self.assertRaises(ValueError, msg=url):
                load(url)
        for token in ("", "short", "bad token " * 5):
            with self.assertRaises(ValueError) as caught:
                load("http://10.0.0.2:5000", token)
            if token:
                self.assertNotIn(token, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
