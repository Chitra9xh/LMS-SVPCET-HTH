"""Sense HAT readings for the mobile barn station.

Print readings on the Raspberry Pi with: python3 barn/sensors.py
"""

import logging
import math
import time
from pathlib import Path

log = logging.getLogger(__name__)

TILT_SAMPLES = 10
# Gravity alone reads 1 g. Outside this band the chassis is accelerating.
GRAVITY_RANGE_G = (0.8, 1.2)
CPU_TEMPERATURE = Path("/sys/class/thermal/thermal_zone0/temp")


def open_sense_hat():
    """Return the Sense HAT, or None if it cannot be opened now."""
    from sense_hat import SenseHat  # Installed only on the Raspberry Pi.

    try:
        return SenseHat()
    except OSError as problem:
        log.warning("Sense HAT unavailable: %s", problem)
        return None


def in_range(valid, value, low, high, digits):
    """Round a usable value. Return None for anything else."""
    if not valid or not math.isfinite(value) or not low <= value <= high:
        return None
    return round(value, digits)


def normalize_angle(degrees):
    """Round to 0.1 degree within -180 <= angle < 180."""
    angle = round((degrees + 180) % 360 - 180, 1)
    return -180.0 if angle >= 180 else angle


# The public Sense HAT getters return 0 or the previous value when a read
# fails. The functions below use the driver's validity flags instead, so a real
# zero stays distinct from a failure.


def read_humidity_sensor(sense):
    """Return temperature in Celsius and relative humidity in percent.

    The temperature is uncorrected. Processor heat can raise it.
    """
    sense._init_humidity()
    humidity_valid, humidity, temperature_valid, temperature = (
        sense._humidity.humidityRead()
    )
    return (
        in_range(temperature_valid, temperature, -40, 120, 1),
        in_range(humidity_valid, humidity, 0, 100, 1),
    )


def read_pressure_sensor(sense):
    """Return atmospheric pressure in hPa."""
    sense._init_pressure()
    valid, pressure, _, _ = sense._pressure.pressureRead()
    return (in_range(valid, pressure, 260, 1260, 1),)


def read_tilt(sense):
    """Return roll and pitch in degrees from the direction of gravity.

    The library's fused orientation needs continuous polling. Averaged
    acceleration suits occasional readings and ignores magnetic interference.
    """
    samples = [sense._get_raw_data("accelValid", "accel") for _ in range(TILT_SAMPLES)]
    samples = [sample for sample in samples if sample is not None]
    if not samples:
        return None, None
    x, y, z = (sum(s[axis] for s in samples) / len(samples) for axis in "xyz")
    low, high = GRAVITY_RANGE_G
    if not low <= math.hypot(x, y, z) <= high:
        return None, None
    roll = math.degrees(math.atan2(y, z))
    pitch = math.degrees(-math.atan2(x, math.hypot(y, z)))
    return normalize_angle(roll), normalize_angle(pitch)


SENSORS = (
    (read_humidity_sensor, ("temperature_c", "humidity_pct")),
    (read_pressure_sensor, ("pressure_hpa",)),
    (read_tilt, ("roll_deg", "pitch_deg")),
)


def read_measurements(sense):
    """Read every sensor. A failed sensor gives None without affecting others."""
    readings = {}
    for read, fields in SENSORS:
        values = (None,) * len(fields)
        if sense is not None:
            try:
                values = read(sense)
            except OSError as problem:
                log.warning("%s failed: %s", read.__name__, problem)
        readings.update(zip(fields, values))
    return readings


def processor_temperature_c():
    """Return the Raspberry Pi processor temperature for heat comparisons."""
    try:
        return int(CPU_TEMPERATURE.read_text()) / 1000
    except (OSError, ValueError):
        return None


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sense = None
    try:
        while True:
            sense = sense or open_sense_hat()
            print(read_measurements(sense), "processor_c:", processor_temperature_c())
            time.sleep(2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
