"""BrickPi3 access for the two EV3 drive motors and the EV3 ultrasonic sensor.

Run `python motors.py` on the rover to check the wiring. It leaves the motors
unpowered: turn each wheel by hand and watch which reading changes.
"""

import math
import time

LEFT_MOTOR = "PORT_D"
RIGHT_MOTOR = "PORT_C"
ULTRASONIC = "PORT_2"

# Initial limit. Raise it only after measuring braking distance on the chassis.
MAX_POWER_PCT = 30

# EV3 ultrasonic range. The sensor reports 0 while starting and 255 for no echo.
MIN_DISTANCE_CM = 3
MAX_DISTANCE_CM = 250


class HardwareError(Exception):
    """The BrickPi3 is missing, not responding or unable to drive the motors."""


def bounded_power(power):
    """Return a whole motor percentage within the local limit."""
    if not math.isfinite(power):
        raise ValueError("Motor power must be finite")
    return int(max(-MAX_POWER_PCT, min(MAX_POWER_PCT, power)))


class BrickPiHardware:
    """Motors are stationary after construction and unpowered after close()."""

    def __init__(self):
        # The driver calls sys.exit() when spidev or the SPI device is missing.
        try:
            import brickpi3

            self.board = brickpi3.BrickPi3()
        except (Exception, SystemExit) as error:
            raise HardwareError(f"BrickPi3 unavailable: {error}") from error

        self._sensor_error = brickpi3.SensorError
        self._left = getattr(self.board, LEFT_MOTOR)
        self._right = getattr(self.board, RIGHT_MOTOR)
        self._sonar = getattr(self.board, ULTRASONIC)
        try:
            # Clear anything a previous process left running on the board.
            self.board.reset_all()
            self.stop()
            self.board.set_sensor_type(
                self._sonar, self.board.SENSOR_TYPE.EV3_ULTRASONIC_CM
            )
        except (OSError, HardwareError) as error:
            self.close()
            raise HardwareError(f"BrickPi3 setup failed: {error}") from error

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def set_power(self, left, right):
        """Set signed motor percentages. Any failure stops both motors."""
        left, right = bounded_power(left), bounded_power(right)
        try:
            self.board.set_motor_power(self._left, left)
            self.board.set_motor_power(self._right, right)
            flags = self._motor_flags()
        except OSError as error:
            self.stop()
            raise HardwareError(f"Motor command failed: {error}") from error
        if (left or right) and flags & self.board.MOTOR_STATUS_FLAG.LOW_VOLTAGE_FLOAT:
            self.stop()
            raise HardwareError("Motor supply voltage is too low")

    def stop(self):
        """Zero both motors in one message and confirm that the board responds."""
        try:
            self.board.set_motor_power(self._left | self._right, 0)
            self._motor_flags()
        except OSError as error:
            raise HardwareError(f"Motor stop unconfirmed: {error}") from error

    def read_distance_cm(self):
        """Return the distance, or None if it is unavailable or out of range."""
        try:
            distance = self.board.get_sensor(self._sonar)
        except self._sensor_error:
            return None
        except OSError as error:
            raise HardwareError(f"Ultrasonic read failed: {error}") from error
        return distance if MIN_DISTANCE_CM <= distance <= MAX_DISTANCE_CM else None

    def close(self):
        """Stop, then release the motors and sensor even if the stop failed."""
        try:
            self.stop()
        except HardwareError:
            pass
        try:
            self.board.reset_all()
        except OSError:
            pass

    def _motor_flags(self):
        # Motor writes are unacknowledged. A status read fails if the board is gone.
        return (
            self.board.get_motor_status(self._left)[0]
            | self.board.get_motor_status(self._right)[0]
        )


class FakeHardware:
    """In-memory substitute for testing control logic without a rover."""

    def __init__(self, distance_cm=100.0):
        self.distance_cm = distance_cm
        self.power = (0, 0)
        self.error = None

    def set_power(self, left, right):
        power = bounded_power(left), bounded_power(right)
        if self.error:
            self.stop()
            raise self.error
        self.power = power

    def stop(self):
        self.power = (0, 0)

    def read_distance_cm(self):
        if self.error:
            raise self.error
        return self.distance_cm

    def close(self):
        self.stop()


def check_wiring():
    """Print readings without powering the motors."""
    with BrickPiHardware() as hardware:
        board = hardware.board
        board.set_motor_power(hardware._left | hardware._right, board.MOTOR_FLOAT)
        print(f"Hardware {board.get_version_hardware()}", end=", ")
        print(f"firmware {board.get_version_firmware()}", end=", ")
        print(f"motor supply {board.get_voltage_battery():.1f} V")
        print("Turn each wheel forward by hand. Press Ctrl+C to finish.")
        while True:
            left = board.get_motor_status(hardware._left)[2]
            right = board.get_motor_status(hardware._right)[2]
            distance = hardware.read_distance_cm()
            print(f"left {left} deg, right {right} deg, distance {distance} cm")
            time.sleep(0.5)


if __name__ == "__main__":
    try:
        check_wiring()
    except KeyboardInterrupt:
        pass
