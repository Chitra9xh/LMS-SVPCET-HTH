"""Local movement decisions. Nothing else on the rover should command the motors."""

import math

from motors import MAX_POWER_PCT

# Signs of the left and right motors. Turns pivot in place.
DIRECTIONS = {
    "forward": (1, 1),
    "backward": (-1, -1),
    "left": (-1, 1),
    "right": (1, -1),
}

# The only ultrasonic sensor faces forward. It says nothing about other directions.
MEASURED_DIRECTIONS = {"forward"}


class UnsafeState(Exception):
    """The command is valid but must not move the rover now."""


class RoverControl:
    """Idle and manual control.

    min_clearance_cm must come from braking tests on the chassis. Without it,
    all movement is rejected.
    """

    def __init__(self, hardware, min_clearance_cm=None):
        self._hardware = hardware
        self._min_clearance_cm = min_clearance_cm
        self.mode = "idle"
        self._hardware.stop()

    def manual(self, direction, speed_pct):
        """Start moving from idle at a percentage of the local power limit."""
        if not isinstance(direction, str) or direction not in DIRECTIONS:
            raise ValueError("direction must be forward, backward, left or right")
        if type(speed_pct) is not int or not 1 <= speed_pct <= 100:
            raise ValueError("speed_pct must be an integer from 1 to 100")
        if self.mode != "idle":
            raise UnsafeState("Stop before starting another movement")
        self._require_clearance(direction)

        power = math.ceil(speed_pct * MAX_POWER_PCT / 100)
        left, right = DIRECTIONS[direction]
        self._hardware.set_power(left * power, right * power)
        self.mode = "manual"

    def stop(self):
        """Zero both motors and return to idle. Safe to repeat."""
        self._hardware.stop()
        self.mode = "idle"

    def _require_clearance(self, direction):
        if self._min_clearance_cm is None:
            raise UnsafeState("Clearance limit has not been validated")
        if direction not in MEASURED_DIRECTIONS:
            raise UnsafeState(f"Clearance cannot be verified for {direction}")
        distance = self._hardware.read_distance_cm()
        if distance is None:
            raise UnsafeState("Obstacle distance is unavailable")
        if not distance >= self._min_clearance_cm:
            raise UnsafeState("Obstacle is too close")
