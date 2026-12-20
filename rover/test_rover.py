"""Run from the repository root with: python -m unittest discover -s rover"""

import logging
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import motors
import safety
from following import MAX_OBSERVATION_AGE_S, Detection, Observation
from motors import BrickPiHardware, FakeHardware, HardwareError
from safety import RoverControl, StaleControl, UnsafeState

logging.disable(logging.CRITICAL)


class DriverTest(unittest.TestCase):
    """The real hardware class against a simulated brickpi3 module."""

    def setUp(self):
        self.board = MagicMock(PORT_B=2, PORT_C=4, PORT_1=1)
        self.board.MOTOR_STATUS_FLAG.LOW_VOLTAGE_FLOAT = 1
        self.board.get_motor_status.return_value = [0, 0, 0, 0]
        self.module = MagicMock(SensorError=type("SensorError", (Exception,), {}))
        self.module.BrickPi3.return_value = self.board
        patcher = patch.dict(sys.modules, brickpi3=self.module)
        patcher.start()
        self.addCleanup(patcher.stop)

    def powers(self):
        return [call.args for call in self.board.set_motor_power.call_args_list]

    def test_starts_stationary_and_bounds_power(self):
        hardware = BrickPiHardware()
        self.assertEqual(self.powers(), [(6, 0)])
        hardware.set_power(500, -500)
        limit = motors.MAX_POWER_PCT
        self.assertEqual(self.powers()[1:], [(2, limit), (4, -limit)])
        with self.assertRaises(ValueError):
            hardware.set_power(float("nan"), 0)

    def test_driver_exit_is_reported_as_hardware_error(self):
        self.module.BrickPi3.side_effect = SystemExit(-1)
        with self.assertRaises(HardwareError):
            BrickPiHardware()

    def test_invalid_readings_are_unavailable(self):
        hardware = BrickPiHardware()
        for raw, expected in ((0, None), (2.9, None), (83.4, 83.4), (255, None)):
            self.board.get_sensor.return_value = raw
            self.assertEqual(hardware.read_distance_cm(), expected)
        self.board.get_sensor.side_effect = self.module.SensorError()
        self.assertIsNone(hardware.read_distance_cm())

    def test_motor_fault_sends_stop(self):
        hardware = BrickPiHardware()
        self.board.get_motor_status.return_value = [1, 0, 0, 0]
        with self.assertRaises(HardwareError):
            hardware.set_power(10, 10)
        self.assertEqual(self.powers()[-1], (6, 0))

    def test_close_releases_board_when_stop_fails(self):
        hardware = BrickPiHardware()
        self.board.reset_all.reset_mock()
        self.board.get_motor_status.side_effect = OSError
        hardware.close()
        self.board.reset_all.assert_called_once()


class ControlTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.latch = Path(folder.name) / "latch"
        self.latch.write_text("clear")
        self.now = 1000.0
        self.hardware = FakeHardware()
        self.seen = None
        self.control = self.restart()

    def restart(self, min_clearance_cm=40):
        control = RoverControl(
            self.hardware,
            self.latch,
            min_clearance_cm,
            clock=lambda: self.now,
            observe=lambda: self.seen,
        )
        control.check()
        return control

    def drive(self, direction="forward", speed_pct=20):
        control_id = self.control.status()["control_id"]
        return self.control.manual(control_id, direction, speed_pct)["control_id"]

    def see(self, *boxes):
        """Set a new camera result. Each box is (centre x, width) in pixels."""
        cows = [Detection(x - w / 2, 200, x + w / 2, 300, 0.9) for x, w in boxes]
        self.seen = Observation(self.now, self.now, 640, 480, tuple(cows))

    def follow(self):
        control_id = self.control.status()["control_id"]
        return self.control.follow(control_id)["control_id"]

    def assert_stopped(self, reason, mode="idle"):
        status = self.control.status()
        self.assertEqual(self.hardware.power, (0, 0))
        self.assertFalse(status["moving"])
        self.assertEqual((status["mode"], status["stop_reason"]), (mode, reason))

    # Movement

    def test_starts_idle(self):
        self.assert_stopped(None)
        self.assertRegex(self.control.status()["control_id"], r"^[0-9a-f]{16}$")

    def test_directions_and_speed_scaling(self):
        cases = (
            ("forward", 20, (6, 6)),
            ("backward", 100, (-30, -30)),
            ("left", 20, (-6, 6)),
            ("right", 1, (1, -1)),
        )
        with patch.object(safety, "MEASURED_DIRECTIONS", safety.DIRECTIONS):
            for direction, speed, power in cases:
                self.drive(direction, speed)
                self.assertEqual(self.hardware.power, power)
                self.assertIsNone(self.control.status()["control_id"])
                self.control.stop()
                self.assert_stopped("operator")

    def test_invalid_commands_are_rejected(self):
        for speed in (0, 101, True, 20.0, "20", None):
            with self.assertRaises(ValueError):
                self.drive(speed_pct=speed)
        for direction in ("up", None, []):
            with self.assertRaises(ValueError):
                self.drive(direction)
        self.assert_stopped(None)

    def test_unmeasured_directions_are_rejected(self):
        for direction in ("backward", "left", "right"):
            with self.assertRaises(UnsafeState):
                self.drive(direction)
        self.assert_stopped(None)

    def test_movement_needs_a_validated_clearance_limit(self):
        for limit in (None, float("nan")):
            self.control = self.restart(limit)
            with self.assertRaises(UnsafeState):
                self.drive()
            self.assert_stopped(None)

    def test_direction_change_needs_a_stop(self):
        control_id = self.drive()
        with self.assertRaises(UnsafeState):
            self.control.manual(control_id, "forward", 100)
        self.assertEqual(self.hardware.power, (6, 6))

    # Obstacles

    def test_movement_needs_a_clear_fresh_reading(self):
        for distance in (39.9, None):
            self.hardware.distance_cm = distance
            self.control.check()
            with self.assertRaises(UnsafeState):
                self.drive()
        self.hardware.distance_cm = 100.0
        self.control.check()
        self.now += 0.21
        with self.assertRaises(UnsafeState):
            self.drive()
        self.assert_stopped(None)
        self.assertIsNone(self.control.status()["obstacle_cm"])

    def test_obstacle_while_moving_stops_without_resuming(self):
        for distance, reason in ((39.9, "obstacle"), (None, "sensor_unavailable")):
            self.hardware.distance_cm = 100.0
            self.control.check()
            control_id = self.drive()
            self.hardware.distance_cm = distance
            self.control.check()
            self.assert_stopped(reason)
            self.hardware.distance_cm = 100.0
            self.control.check()
            self.assert_stopped(reason)
            with self.assertRaises(StaleControl):
                self.control.renew(control_id)

    def test_renewal_cannot_outlive_the_watchdog(self):
        control_id = self.drive()
        self.now += 0.21
        with self.assertRaises(StaleControl):
            self.control.renew(control_id)
        self.assert_stopped("sensor_unavailable")

    # Following

    def test_follow_drives_straight_and_reports_the_target(self):
        self.see((400, 100))
        self.assertTrue(self.control.status()["camera_ready"])
        self.follow()
        self.assertEqual(self.hardware.power, (15, 15))
        self.assertEqual(
            self.control.status(),
            {"mode": "follow", "moving": True, "obstacle_cm": 100.0,
             "target_locked": True, "camera_ready": True, "stop_reason": None,
             "control_id": None},
        )

    def test_follow_holds_still_near_the_cow(self):
        self.see((320, 400))
        self.follow()
        self.assertEqual(self.hardware.power, (0, 0))
        status = self.control.status()
        self.assertEqual((status["mode"], status["moving"]), ("follow", False))

    def test_follow_needs_one_clear_target_and_a_fresh_result(self):
        with self.assertRaises(UnsafeState):
            self.follow()
        for boxes in ((), ((60, 100),), ((270, 100), (370, 100))):
            self.see(*boxes)
            with self.assertRaises(UnsafeState):
                self.follow()
        self.assert_stopped(None)
        self.assertFalse(self.control.status()["target_locked"])

    def test_follow_obeys_the_manual_movement_checks(self):
        self.see((320, 100))
        self.hardware.distance_cm = 39.9
        self.control.check()
        with self.assertRaises(UnsafeState):
            self.follow()
        self.hardware.distance_cm = 100.0
        self.control = self.restart(None)
        with self.assertRaises(UnsafeState):
            self.follow()
        with self.assertRaises(StaleControl):
            self.control.follow("0" * 16)
        self.control = self.restart()
        self.control.emergency_stop()
        with self.assertRaises(UnsafeState):
            self.follow()
        self.assert_stopped("emergency_stop", "emergency_stop")

    def test_every_follow_failure_stops_without_resuming(self):
        def no_camera():
            self.seen = None

        def obstacle():
            self.hardware.distance_cm = 39.9

        def no_sonar():
            self.hardware.distance_cm = None

        def motor_fault():
            self.see((320, 250))
            self.hardware.error = HardwareError("lost")

        cases = (
            (lambda: self.see(), "target_lost"),
            (lambda: self.see((320, 100), (330, 100)), "target_lost"),
            (lambda: self.see((500, 100)), "target_lost"),
            (no_camera, "sensor_unavailable"),
            (no_sonar, "sensor_unavailable"),
            (obstacle, "obstacle"),
            (motor_fault, "fault"),
        )
        for fail, reason in cases:
            with self.subTest(reason=reason):
                self.see((320, 100))
                control_id = self.follow()
                self.now += 0.1
                fail()
                self.control.check()
                self.assert_stopped(reason)
                self.hardware.distance_cm, self.hardware.error = 100.0, None
                self.now += 0.1
                self.see((320, 100))
                self.control.check()
                self.assert_stopped(reason)
                with self.assertRaises(StaleControl):
                    self.control.renew(control_id)

    def test_new_camera_results_never_extend_a_follow_command(self):
        self.see((320, 100))
        self.follow()
        for _ in range(4):
            self.now += 0.12
            self.see((320, 100))
            self.control.check()
        self.assertTrue(self.control.status()["moving"])
        self.now += 0.03
        self.see((320, 100))
        self.control.check()
        self.assert_stopped("watchdog")

    def test_renewed_follow_tracks_until_the_operator_stops(self):
        self.see((320, 100))
        control_id = self.follow()
        for _ in range(10):
            self.now += 0.1
            self.see((320, 100))
            self.control.check()
            control_id = self.control.renew(control_id)["control_id"]
        self.assertEqual(self.hardware.power, (15, 15))
        self.control.emergency_stop()
        self.control.check()
        self.assert_stopped("emergency_stop", "emergency_stop")

    def test_motor_fault_while_following_stops(self):
        self.see((320, 100))
        self.follow()
        self.now += 0.1
        self.see((320, 250))  # A closer cow needs a new motor command.
        with patch.object(self.hardware, "set_power", side_effect=HardwareError):
            self.control.check()
        self.assert_stopped("fault")

    def test_broken_camera_callback_stops_following(self):
        self.see((320, 100))
        self.follow()
        with patch.object(self.control, "_observe", side_effect=RuntimeError):
            self.control.check()
            self.assert_stopped("sensor_unavailable")

    # Watchdog and identifiers

    def test_command_expires_at_500_ms(self):
        self.drive()
        for _ in range(4):
            self.now += 0.1249
            self.control.check()
        self.assertTrue(self.control.status()["moving"])
        self.now += 0.001
        self.control.check()
        self.assert_stopped("watchdog")

    def test_only_timely_renewals_extend_movement(self):
        control_id = self.drive()
        for _ in range(10):
            self.now += 0.19
            self.control.check()
            control_id = self.control.renew(control_id)["control_id"]
        self.now += 0.5
        with self.assertRaises(StaleControl):
            self.control.renew(control_id)
        self.assert_stopped("watchdog")

    def test_identifiers_are_single_use(self):
        first = self.control.status()["control_id"]
        second = self.drive()
        self.control.renew(second)
        for used in (first, second):
            with self.assertRaises(StaleControl):
                self.control.renew(used)
        self.control.stop()
        with self.assertRaises(StaleControl):
            self.control.manual(second, "forward", 20)
        with self.assertRaises(UnsafeState):
            self.control.renew(self.control.status()["control_id"])
        self.assert_stopped("operator")

    def test_connection_loss_stops_and_replaces_the_idle_identifier(self):
        self.drive()
        self.control.connection_lost()
        self.assert_stopped("connection_lost")
        idle_id = self.control.status()["control_id"]
        self.control.connection_lost()
        with self.assertRaises(StaleControl):
            self.control.manual(idle_id, "forward", 20)

    # Faults

    def test_hardware_faults_stop_movement(self):
        self.drive()
        self.hardware.error = HardwareError("lost")
        self.control.check()
        self.assert_stopped("fault")
        self.hardware.error = None
        self.control = self.restart()
        self.assert_stopped(None)
        self.hardware.error = HardwareError("lost")
        with self.assertRaises(HardwareError):
            self.drive()
        self.assert_stopped("fault")

    def test_unconfirmed_stop_is_reported_and_retried(self):
        self.drive()
        with patch.object(self.hardware, "stop", Mock(side_effect=HardwareError)):
            with self.assertRaises(HardwareError):
                self.control.stop()
            with self.assertRaises(UnsafeState):
                self.drive()
        self.control.check()
        self.assert_stopped("fault")

    # Emergency stop

    def test_emergency_stop_latches_until_reset(self):
        self.drive()
        self.control.emergency_stop()
        self.control.stop()
        self.control.connection_lost()
        self.control.check()
        self.assert_stopped("emergency_stop", "emergency_stop")
        with self.assertRaises(UnsafeState):
            self.drive()
        with self.assertRaises(StaleControl):
            self.control.reset("0" * 16)
        self.control.reset(self.control.status()["control_id"])
        self.control.check()
        self.assert_stopped(None)
        with self.assertRaises(UnsafeState):
            self.control.reset(self.control.status()["control_id"])

    def test_emergency_stop_survives_restart(self):
        self.control.emergency_stop()
        self.control = self.restart()
        self.assert_stopped("emergency_stop", "emergency_stop")
        self.control.reset(self.control.status()["control_id"])
        self.control = self.restart()
        self.assert_stopped(None)

    def test_uncertain_latch_counts_as_latched(self):
        for content in (b"", b"cle", b"\xff", None):
            self.latch.unlink()
            if content is not None:
                self.latch.write_bytes(content)
            self.control = self.restart()
            self.assert_stopped("emergency_stop", "emergency_stop")
            self.latch.write_text("clear")

    def test_latch_storage_failure_keeps_the_rover_stopped(self):
        self.drive()
        with patch.object(self.control, "_save_latch", side_effect=OSError):
            with self.assertRaises(HardwareError):
                self.control.emergency_stop()
            with self.assertRaises(HardwareError):
                self.control.reset(self.control.status()["control_id"])
        self.assert_stopped("emergency_stop", "emergency_stop")

    # Real clock

    def test_watchdog_thread_stops_an_abandoned_movement(self):
        self.control = RoverControl(self.hardware, self.latch, 40)
        self.addCleanup(self.control.close)
        self.control.start()
        time.sleep(0.1)
        started = time.monotonic()
        self.drive()
        while self.hardware.power != (0, 0) and time.monotonic() - started < 2:
            time.sleep(0.005)
        self.assertGreaterEqual(time.monotonic() - started, 0.45)
        self.assertLess(time.monotonic() - started, 0.7)
        self.assert_stopped("watchdog")

    def test_frozen_camera_stops_a_renewed_follow(self):
        captured_at = time.monotonic()

        def observe():  # The camera froze after one image.
            if time.monotonic() - captured_at <= MAX_OBSERVATION_AGE_S:
                return result
            return None

        result = Observation(
            captured_at, captured_at, 640, 480, (Detection(270, 200, 370, 300, 0.9),)
        )
        self.control = RoverControl(self.hardware, self.latch, 40, observe=observe)
        self.addCleanup(self.control.close)
        self.control.start()
        time.sleep(0.1)
        control_id = self.follow()
        with self.assertRaises(StaleControl):
            while time.monotonic() - captured_at < 2:
                control_id = self.control.renew(control_id)["control_id"]
                time.sleep(0.05)
        self.assertLess(time.monotonic() - captured_at, MAX_OBSERVATION_AGE_S + 0.2)
        self.assert_stopped("sensor_unavailable")

    def test_close_stops_movement_and_prevents_more(self):
        self.drive()
        self.control.close()
        self.assertEqual(self.hardware.power, (0, 0))
        with self.assertRaises(UnsafeState):
            self.drive()


if __name__ == "__main__":
    unittest.main()
