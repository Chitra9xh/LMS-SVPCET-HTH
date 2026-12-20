"""Choose one cow and calculate wheel speeds to follow it.

This module only calculates. It never commands the motors. The safety controller
uses it, so it must not need the camera or detection packages.
"""

from typing import NamedTuple

# Counted from image capture, so it includes the detection time.
MAX_OBSERVATION_AGE_S = 0.5

# Starting points. Validate them on the rover.
# Offsets run from -1 at the left image edge to 1 at the right edge.
MAX_OFFSET = 0.4  # The ultrasonic sensor only covers the area ahead.
MIN_OFFSET_GAP = 0.2
MIN_MATCH = 0.3
# Sizes and speeds are fractions of the image and of the local power limit.
STOP_SIZE = 0.6
SPEED_GAIN = 1.5
MAX_SPEED = 0.5
STEER_GAIN = 1.0


class Detection(NamedTuple):
    """One cow, as a box in image pixels."""

    left: float
    top: float
    right: float
    bottom: float
    confidence: float


class Observation(NamedTuple):
    """The result for one image. No detections means that no cow was found."""

    captured_at: float  # time.monotonic() seconds
    finished_at: float
    width: int
    height: int
    detections: tuple


class NoTarget(Exception):
    """There is no single cow that can be followed with confidence."""


def overlap(a, b):
    """Return the intersection of two boxes divided by their union."""
    width = min(a.right, b.right) - max(a.left, b.left)
    height = min(a.bottom, b.bottom) - max(a.top, b.top)
    if width <= 0 or height <= 0:
        return 0.0
    shared = width * height
    areas = sum((c.right - c.left) * (c.bottom - c.top) for c in (a, b))
    return shared / (areas - shared)


def offset(cow, observation):
    """Return the horizontal position of a cow relative to the image centre."""
    return (cow.left + cow.right) / observation.width - 1


def choose_target(observation):
    """Return the cow nearest the image centre, unless the choice is unclear."""
    cows = sorted(
        observation.detections, key=lambda cow: abs(offset(cow, observation))
    )
    if not cows:
        raise NoTarget("No cow is visible")
    distances = [abs(offset(cow, observation)) for cow in cows]
    if distances[0] > MAX_OFFSET:
        raise NoTarget("No cow is near the image centre")
    if len(cows) > 1 and distances[1] - distances[0] < MIN_OFFSET_GAP:
        raise NoTarget("More than one cow is near the image centre")
    return cows[0]


class TargetFollower:
    """Follow the cow chosen from one observation, until it is lost.

    Create a new follower for every follow command. The target is temporary and
    says nothing about which animal it is. Any NoTarget error is final.

    max_steer limits how much slower the inner wheel may turn, from 0 to 1. Keep
    it at 0, straight ahead only, until clearance on curves has been tested.
    Neither wheel ever reverses.
    """

    def __init__(self, observation, max_steer=0.0):
        if not 0 <= max_steer <= 1:
            raise ValueError("max_steer must be from 0 to 1")
        self._max_steer = max_steer
        self._last = observation
        self._target = choose_target(observation)
        self._speeds = self._calculate()

    def update(self, observation):
        """Return left and right speeds from 0 to 1, or raise NoTarget."""
        if self._target is None:
            raise NoTarget("The target was already lost")
        if observation is self._last:
            return self._speeds
        target, self._target = self._target, None
        gap = observation.captured_at - self._last.captured_at
        if not 0 < gap <= MAX_OBSERVATION_AGE_S:
            raise NoTarget("Too much time between images")
        if observation[2:4] != self._last[2:4]:
            raise NoTarget("The image size changed")
        matches = [
            cow for cow in observation.detections if overlap(cow, target) >= MIN_MATCH
        ]
        if len(matches) != 1:
            raise NoTarget("Target unclear" if matches else "Target lost")
        if abs(offset(matches[0], observation)) > MAX_OFFSET:
            raise NoTarget("The target left the image centre")
        self._last, self._target = observation, matches[0]
        self._speeds = self._calculate()
        return self._speeds

    def _calculate(self):
        """Slow down as the cow fills the image, and turn towards it."""
        cow, seen = self._target, self._last
        size = max(
            (cow.right - cow.left) / seen.width, (cow.bottom - cow.top) / seen.height
        )
        speed = min(MAX_SPEED, max(0.0, SPEED_GAIN * (STOP_SIZE - size)))
        steer = STEER_GAIN * offset(cow, seen)
        steer = max(-self._max_steer, min(self._max_steer, steer))
        return speed * min(1.0, 1 + steer), speed * min(1.0, 1 - steer)
