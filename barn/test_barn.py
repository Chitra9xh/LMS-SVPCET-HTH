"""Run from the repository root with: python -m unittest discover -s barn"""

import logging
import math
import sys
import unittest
from unittest.mock import Mock, patch

import sensors

logging.disable(logging.CRITICAL)

NOTHING = dict.fromkeys(
    ("temperature_c", "humidity_pct", "pressure_hpa", "roll_deg", "pitch_deg")
)


class FakeSenseHat:
    """The parts of the Sense HAT library used by the station."""

    def __init__(self):
        self.humidity = (1, 64.04, 1, 28.46)
        self.pressure = (1, 1008.24, 1, 30.0)
        self.accel = {"x": 0.0, "y": 0.0, "z": 1.0}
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


if __name__ == "__main__":
    unittest.main()
