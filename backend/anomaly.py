"""Experimental rules for accepted telemetry and device snapshots. No I/O."""

from collections import deque
from copy import copy, deepcopy
from dataclasses import dataclass
from math import isfinite
from statistics import median


HEALTH_MESSAGES = {
    "elevated_contact_temp": "Experimental signal. Contact temperature stayed high. Check the probe.",
    "unusual_heart_rate": "Experimental signal. Heart rate stayed outside this animal's usual range.",
    "low_activity": "Experimental signal. Activity stayed below this animal's baseline.",
    "high_activity": "Experimental signal. Activity stayed above this animal's baseline.",
}
HEALTH_FIELDS = {
    "elevated_contact_temp": "contact_temp_c",
    "unusual_heart_rate": "heart_rate_bpm",
    "low_activity": "activity",
    "high_activity": "activity",
}


@dataclass(frozen=True)
class HealthConfig:
    """Short demonstration windows, counted in valid samples per measurement.

    Thresholds describe changes from a personal median, not veterinary limits.
    Start with a stable period. A condition already present throughout warm-up
    cannot be distinguished from the animal's usual readings.
    """

    window: int = 5
    warmup: int = 10
    baseline_size: int = 31
    persistence: int = 3
    temp_rise_c: float = 1.5
    heart_delta_bpm: float = 20
    activity_floor_g: float = 0.02

    def __post_init__(self):
        counts = self.window, self.warmup, self.baseline_size, self.persistence
        if any(type(n) is not int or n < 1 for n in counts):
            raise ValueError("Sample counts must be positive integers")
        if self.window < 3 or self.window % 2 == 0:
            raise ValueError("Use an odd median window of at least three readings")
        if not self.window <= self.warmup <= self.baseline_size:
            raise ValueError("Warm-up must cover the median window and fit the baseline")
        limits = self.temp_rise_c, self.heart_delta_bpm, self.activity_floor_g
        if any(type(x) not in (int, float) or not isfinite(x) or x <= 0 for x in limits):
            raise ValueError("Change thresholds must be finite and positive")


class _Signal:
    """Separate the short filter from the longer history of ordinary readings."""

    def __init__(self, config):
        self.recent = deque(maxlen=config.window)
        self.baseline = deque(maxlen=config.baseline_size)
        self.last_valid = None
        self.direction = 0
        self.streak = 0

    def sample(self, value, tick, fresh_for, warmup):
        if value is None:
            self.streak = 0
            return None
        if self.last_valid is not None and tick - self.last_valid >= fresh_for:
            self.recent.clear()
            self.streak = 0
        self.last_valid = tick
        self.recent.append(value)
        if len(self.baseline) < warmup:
            self.baseline.append(value)
            return None
        if len(self.recent) < self.recent.maxlen:
            return None
        return median(self.recent), median(self.baseline)

    def confirmed(self, direction, persistence):
        # Count a sustained return to normal (0) just like a rise or fall.
        self.streak = self.streak + 1 if direction == self.direction else 1
        self.direction = direction
        return self.streak >= persistence


class HealthDetector:
    """Evaluate one validated band report at a time in receipt order."""

    def __init__(self, config=HealthConfig()):
        self.config = config
        self._signals = {}
        self._latest = {}

    def staged(self, report):
        """Isolate this band's mutable windows until the caller commits its write."""
        pending = copy(self)
        pending._latest = self._latest.copy()
        pending._signals = self._signals.copy()
        for field in ("contact_temp_c", "heart_rate_bpm", "activity"):
            key = report["source"], report["device_id"], report["animal_id"], field
            if key in self._signals:
                pending._signals[key] = deepcopy(self._signals[key])
        return pending

    def baseline(self, report, kind):
        key = report["source"], report["device_id"], report["animal_id"], HEALTH_FIELDS[kind]
        return list(self._signals[key].baseline)

    def restore(self, alert, samples):
        """Keep an ongoing anomaly from becoming the new normal after restart."""
        field = HEALTH_FIELDS[alert["kind"]]
        key = alert["source"], alert["device_id"], alert["animal_id"], field
        signal = _Signal(self.config)
        signal.baseline.extend(samples)
        self._signals[key] = signal

    def _herd_change(self, source, device, animal, field, tick, fresh_for):
        # Compare changes from personal baselines, so naturally different
        # resting levels do not make a peer look unusual. Count each cow once.
        peers = {}
        for (origin, band), (cow, seen, changes) in self._latest.items():
            if origin != source or band == device or cow == animal:
                continue
            if field in changes and 0 <= tick - seen < fresh_for:
                if cow not in peers or seen > peers[cow][0]:
                    peers[cow] = seen, changes[field]
        if len(peers) >= 2:
            return median(change for _, change in peers.values())
        return None

    def _direction(self, field, change, baseline):
        if field == "contact_temp_c":
            return int(change >= self.config.temp_rise_c)
        if field == "heart_rate_bpm":
            if abs(change) >= self.config.heart_delta_bpm:
                return 1 if change > 0 else -1
            return 0
        # Half or double the usual activity, with a minimum absolute change
        # in g. This remains defined at rest, even for an all-zero baseline.
        if change <= -max(baseline / 2, self.config.activity_floor_g):
            return -1
        if change >= max(baseline, self.config.activity_floor_g):
            return 1
        return 0

    def evaluate(self, report: dict, tick: float, *, fresh_for: float = 6.0) -> dict[str, bool]:
        """Return confirmed rule results keyed by kind. Omitted means unknown.

        True indicates an anomaly, False a sustained absence of that condition.
        Missing evidence must never clear a prior finding. Pass monotonic
        receipt seconds and the band's freshness lifetime (three intervals).
        """
        if not isfinite(tick):
            raise ValueError("Receipt time must be finite")
        if not isfinite(fresh_for) or fresh_for <= 0:
            raise ValueError("Freshness lifetime must be finite and positive")
        source, device, animal = report["source"], report["device_id"], report["animal_id"]
        previous = self._latest.get((source, device))
        if previous and tick <= previous[1]:
            return {}

        config = self.config
        results = {}
        changes = {}
        for field in ("contact_temp_c", "heart_rate_bpm", "activity"):
            key = source, device, animal, field
            if key not in self._signals:
                self._signals[key] = _Signal(config)
            signal = self._signals[key]
            value = report[field]
            if field == "heart_rate_bpm" and report.get("signal_quality") != "good":
                value = None
            sample = signal.sample(value, tick, fresh_for, config.warmup)
            if sample is None:
                continue

            filtered, baseline = sample
            change = filtered - baseline
            direction = self._direction(field, change, baseline)
            # A lagging filter must not turn the start of a change into
            # recovery, or admit an outlier to the normal history.
            if direction != self._direction(field, value - baseline, baseline):
                signal.streak = 0
                continue

            if field != "activity":
                changes[field] = change
                if direction:
                    herd = self._herd_change(source, device, animal, field, tick, fresh_for)
                    limit = (config.temp_rise_c if field == "contact_temp_c"
                             else config.heart_delta_bpm)
                    if herd is not None and direction * (change - herd) < limit / 2:
                        # A shared shift is inconclusive. Do not learn it as
                        # normal or use it as evidence of individual recovery.
                        signal.streak = 0
                        continue

            if direction == 0:
                signal.baseline.append(value)
            if not signal.confirmed(direction, config.persistence):
                continue
            if field == "contact_temp_c":
                results["elevated_contact_temp"] = direction > 0
            elif field == "heart_rate_bpm":
                results["unusual_heart_rate"] = direction != 0
            else:
                results["low_activity"] = direction < 0
                results["high_activity"] = direction > 0

        self._latest[source, device] = animal, tick, changes
        return results


def calculate_thi(temperature_c: float | None, humidity_pct: float | None) -> float | None:
    """Compute THI from one barn report. Round only for display."""
    if temperature_c is None or humidity_pct is None:
        return None
    scaled = 1.8 * temperature_c
    index = (scaled + 32) - (0.55 - 0.0055 * humidity_pct) * (scaled - 26)
    return index if isfinite(index) else None


@dataclass(frozen=True)
class HeatReading:
    thi: float
    risk: str | None  # Current band, independent of whether a warning is held.
    active: bool


@dataclass(frozen=True)
class HeatThresholds:
    """Experimental THI bands for the demo. These vary across herds and climates."""

    clear: float = 70
    mild: float = 72
    moderate: float = 79
    severe: float = 89

    def __post_init__(self):
        limits = self.clear, self.mild, self.moderate, self.severe
        if any(type(x) not in (int, float) or not isfinite(x) for x in limits):
            raise ValueError("THI thresholds must be finite numbers")
        if not self.clear < self.mild < self.moderate < self.severe:
            raise ValueError("THI thresholds must increase from clear through severe")

    def evaluate(self, report: dict, active: set[tuple[str, str]]) -> HeatReading | None:
        """Use the set of (source, device_id) pairs with active heat warnings.

        Missing input gives no decision. A reading between clear and mild
        preserves this station's previous state. Only a value below clear
        ends an episode, even if the current risk band has already fallen.
        """
        index = calculate_thi(report["temperature_c"], report["humidity_pct"])
        if index is None:
            return None
        if index >= self.severe:
            risk = "severe"
        elif index >= self.moderate:
            risk = "moderate"
        elif index >= self.mild:
            risk = "mild"
        else:
            risk = None
        station = report["source"], report["device_id"]
        held = station in active and index >= self.clear
        return HeatReading(index, risk, risk is not None or held)


def offline_changes(devices, offline: set[tuple[str, str]]) -> dict[tuple[str, str], bool]:
    """Compare a full TelemetryStore.devices() snapshot with known offline pairs.

    True means newly offline, False means recovered. The store checks all
    registered devices against one monotonic instant, even during total
    silence. Its online flag already accounts for restart and null reports.
    Polling requires a running application and reconciliation requests.
    """
    changes = {}
    for device in devices:
        key = device["source"], device["device_id"]
        is_offline = not device["online"]
        if is_offline != (key in offline):
            changes[key] = is_offline
    return changes
