"""Local movement decisions. Nothing else on the rover should command the motors."""

import logging
import math
import os
import secrets
import threading
import time

from following import NoTarget, TargetFollower
from motors import MAX_POWER_PCT, HardwareError

log = logging.getLogger(__name__)

# Signs of the left and right motors. Turns pivot in place.
DIRECTIONS = {
    "forward": (1, 1),
    "backward": (-1, -1),
    "left": (-1, 1),
    "right": (1, -1),
}

# The only ultrasonic sensor faces forward. It says nothing about other directions.
MEASURED_DIRECTIONS = {"forward"}

ACTIVE_MODES = {"manual", "follow"}

# Initial targets. Validate them on the rover.
COMMAND_TIMEOUT_S = 0.5
MAX_READING_AGE_S = 0.2
CHECK_PERIOD_S = 0.02


class UnsafeState(Exception):
    """The command is valid but must not be carried out now."""


class StaleControl(Exception):
    """The control identifier is expired, reused or wrong."""


class RoverControl:
    """Manual and follow control with a watchdog and a persistent emergency stop.

    min_clearance_cm must come from braking tests on the chassis. Without it,
    all movement is rejected. Movement also needs a running watchdog, because
    only the watchdog supplies obstacle readings.

    latch_path stores the emergency state. Anything other than a saved "clear"
    counts as latched, so a new rover needs one explicit reset.

    observe returns the latest camera observation, or None if it is missing or
    too old. Pass Vision.observation. Without it, follow is rejected. It must
    return at once, because the watchdog calls it. max_follow_steer allows curves
    while following. Keep it at 0 until clearance on curves has been tested.

    Call close() on every exit path, including SIGTERM. The motors can keep
    their last power if the process is killed.
    """

    def __init__(
        self,
        hardware,
        latch_path,
        min_clearance_cm=None,
        clock=time.monotonic,
        observe=lambda: None,
        max_follow_steer=0.0,
    ):
        self._hardware = hardware
        self._latch_path = latch_path
        self._min_clearance_cm = min_clearance_cm
        self._clock = clock
        self._observe = observe
        self._max_follow_steer = max_follow_steer
        self._lock = threading.Lock()
        self._closing = threading.Event()
        # A daemon thread would die with the main thread and leave motors running.
        self._watchdog = threading.Thread(target=self._run, name="rover-watchdog")

        self._distance_cm = None
        self._read_at = None
        self._renewed_at = None
        self._power = (0, 0)
        self._follower = None
        self._control_id = secrets.token_hex(8)
        latched = self._load_latch()
        self._mode = "emergency_stop" if latched else "idle"
        self._stop_reason = "emergency_stop" if latched else None
        self._try_stop()

    def start(self):
        """Start the watchdog. Movement is impossible before this."""
        self._watchdog.start()

    def close(self):
        """End the watchdog and release the motors. The latch is kept."""
        self._closing.set()
        if self._watchdog.is_alive():
            self._watchdog.join()
        with self._lock:
            self._halt("operator")
            self._read_at = None
            self._hardware.close()

    def status(self):
        with self._lock:
            # Expire stale movement first, so the report is consistent.
            now = self._clock()
            self._enforce(now)
            active = self._mode in ACTIVE_MODES
            following = self._mode == "follow"
            return {
                "mode": self._mode,
                "moving": self._power != (0, 0),
                "obstacle_cm": self._distance_cm if self._reading_is_fresh(now) else None,
                "target_locked": following,
                "camera_ready": following or self._latest_observation() is not None,
                "stop_reason": self._stop_reason,
                "control_id": None if active else self._control_id,
            }

    def manual(self, control_id, direction, speed_pct):
        """Start moving from idle at a percentage of the local power limit."""
        if not isinstance(direction, str) or direction not in DIRECTIONS:
            raise ValueError("direction must be forward, backward, left or right")
        if type(speed_pct) is not int or not 1 <= speed_pct <= 100:
            raise ValueError("speed_pct must be an integer from 1 to 100")
        with self._lock:
            now = self._clock()
            self._require_ready(now, control_id)
            if direction not in MEASURED_DIRECTIONS:
                raise UnsafeState(f"Clearance cannot be verified for {direction}")

            power = math.ceil(speed_pct * MAX_POWER_PCT / 100)
            left, right = DIRECTIONS[direction]
            self._set_power(left * power, right * power)
            self._mode = "manual"
            self._stop_reason = None
            self._renewed_at = now
            return self._accept()

    def follow(self, control_id):
        """Start following the cow nearest the image centre, from idle.

        Renew it like any movement. Every stop ends it for good. Only a new
        follow command can choose a target again.
        """
        with self._lock:
            now = self._clock()
            self._require_ready(now, control_id)
            observation = self._latest_observation()
            if observation is None:
                raise UnsafeState("No fresh camera result")
            try:
                self._follower = TargetFollower(observation, self._max_follow_steer)
            except NoTarget as problem:
                raise UnsafeState(str(problem)) from problem
            self._mode = "follow"
            self._stop_reason = None
            self._renewed_at = now
            self._enforce(now)
            if self._mode != "follow":
                raise UnsafeState(f"Following stopped: {self._stop_reason}")
            return self._accept()

    def renew(self, control_id):
        """Extend the current movement. An expired movement cannot be renewed."""
        with self._lock:
            now = self._clock()
            self._enforce(now)
            self._require_id(control_id)
            if self._mode not in ACTIVE_MODES:
                raise UnsafeState("No movement to renew")
            self._renewed_at = now
            return self._accept()

    def stop(self):
        """Zero both motors. An emergency stop stays latched."""
        with self._lock:
            self._halt("operator")
            self._require_confirmed_stop()
            return self._acknowledgement()

    def emergency_stop(self):
        """Zero both motors and latch until reset, including across restarts."""
        with self._lock:
            self._halt("emergency_stop")
            try:
                self._save_latch("latched")
            except OSError as error:
                raise HardwareError("Emergency latch could not be saved") from error
            self._require_confirmed_stop()
            return self._acknowledgement()

    def reset(self, control_id):
        """Clear the emergency latch and stay stationary in idle."""
        with self._lock:
            self._require_id(control_id)
            if self._mode != "emergency_stop":
                raise UnsafeState("Emergency stop is not active")
            self._try_stop()
            self._require_confirmed_stop()
            try:
                self._save_latch("clear")
            except OSError as error:
                raise HardwareError("Emergency latch could not be cleared") from error
            self._mode = "idle"
            self._stop_reason = None
            return self._accept()

    def connection_lost(self):
        """Stop on known control loss and invalidate the outstanding identifier."""
        with self._lock:
            self._halt("connection_lost")

    def check(self):
        """Run one watchdog pass. The watchdog thread calls this continuously."""
        with self._lock:
            if not self._stop_confirmed:
                self._try_stop()
            started = self._clock()
            self._enforce(started)
            try:
                self._distance_cm = self._hardware.read_distance_cm()
            except Exception:
                self._distance_cm = None
                if self._mode in ACTIVE_MODES:
                    log.exception("Obstacle reading failed")
                    self._halt("fault")
            self._read_at = started
            self._enforce(self._clock())

    def _run(self):
        while not self._closing.wait(CHECK_PERIOD_S):
            self.check()

    def _enforce(self, now):
        """Stop a movement that has expired or is no longer verified as safe."""
        if self._mode in ACTIVE_MODES:
            expired = now - self._renewed_at >= COMMAND_TIMEOUT_S
            reason = "watchdog" if expired else self._blocked(now)
            if not reason and self._mode == "follow":
                reason = self._steer()
            if reason:
                self._halt(reason)

    def _steer(self):
        """Apply the newest camera result, or return the reason to stop."""
        observation = self._latest_observation()
        if observation is None:
            return "sensor_unavailable"
        try:
            speeds = self._follower.update(observation)
            power = tuple(round(speed * MAX_POWER_PCT) for speed in speeds)
            if power != self._power:
                self._hardware.set_power(*power)
                self._power = power
        except NoTarget as problem:
            log.warning("Following ended: %s", problem)
            return "target_lost"
        except Exception:
            log.exception("Following failed")
            return "fault"
        return None

    def _latest_observation(self):
        try:
            return self._observe()
        except Exception:
            log.exception("Camera result unavailable")
            return None

    def _reading_is_fresh(self, now):
        return self._read_at is not None and now - self._read_at <= MAX_READING_AGE_S

    def _blocked(self, now):
        if not self._reading_is_fresh(now) or self._distance_cm is None:
            return "sensor_unavailable"
        if not self._distance_cm >= self._min_clearance_cm:
            return "obstacle"
        return None

    def _set_power(self, left, right):
        try:
            self._hardware.set_power(left, right)
        except Exception:
            self._halt("fault")
            raise
        self._power = (left, right)

    def _halt(self, reason):
        """Zero the motors first, then record the stop and replace the identifier."""
        self._try_stop()
        self._follower = None
        if reason == "emergency_stop":
            self._mode = self._stop_reason = "emergency_stop"
        elif self._mode != "emergency_stop":
            self._mode = "idle"
            self._stop_reason = reason if self._stop_confirmed else "fault"
        self._control_id = secrets.token_hex(8)
        log.warning("Stopped: %s", self._stop_reason)

    def _try_stop(self):
        self._power = (0, 0)
        try:
            self._hardware.stop()
            self._stop_confirmed = True
        except Exception:
            # The watchdog keeps retrying until the board confirms.
            self._stop_confirmed = False

    def _require_confirmed_stop(self):
        if not self._stop_confirmed:
            raise HardwareError("Motor stop is unconfirmed")

    def _require_ready(self, now, control_id):
        """Check everything that a new movement needs."""
        self._enforce(now)
        self._require_id(control_id)
        if self._mode != "idle":
            raise UnsafeState("Rover must be idle before starting a movement")
        if not self._stop_confirmed:
            raise UnsafeState("The last motor stop is unconfirmed")
        if self._min_clearance_cm is None:
            raise UnsafeState("Clearance limit has not been validated")
        blocked = self._blocked(now)
        if blocked:
            raise UnsafeState(f"Movement blocked: {blocked}")

    def _require_id(self, control_id):
        if not isinstance(control_id, str):
            raise ValueError("control_id must be a string")
        if control_id != self._control_id:
            raise StaleControl("Control identifier is stale")

    def _accept(self):
        self._control_id = secrets.token_hex(8)
        return self._acknowledgement()

    def _acknowledgement(self):
        return {"mode": self._mode, "control_id": self._control_id}

    def _load_latch(self):
        try:
            with open(self._latch_path, encoding="ascii") as file:
                return file.read() != "clear"
        except (OSError, ValueError):
            return True

    def _save_latch(self, state):
        with open(self._latch_path, "w", encoding="ascii") as file:
            file.write(state)
            file.flush()
            os.fsync(file.fileno())
