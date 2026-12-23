"""Deterministic sensor models.

Each model owns a random.Random seeded from (seed, sensor name), and its
output depends only on the sample index n. So reading n of a sensor is the
same in every run with the same seed, regardless of timing, of the other
sensors, or of injected faults (faults change what is *sent*, never the
generator). Values are quantised to each sensor's reporting resolution.
"""

import math
import random
from dataclasses import dataclass
from typing import Protocol

KNOT_MS = 0.514444
M_PER_DEG_LAT = 111_320.0


class SensorModel(Protocol):
    name: str
    period_s: float

    def sample(self, n: int) -> dict[str, float | int]: ...


def _rng(seed: int, name: str) -> random.Random:
    # String seeds are hashed deterministically by random.Random (not by hash()).
    return random.Random(f"{seed}:{name}")


@dataclass
class _Ar1:
    """First-order autoregressive noise: GPS error drifts instead of jumping."""

    rng: random.Random
    sigma: float
    rho: float
    value: float = 0.0

    def step(self) -> float:
        self.value = self.rho * self.value + math.sqrt(1 - self.rho**2) * self.rng.gauss(0.0, self.sigma)
        return self.value


class GpsModel:
    """Patrols a 400 m-radius circle at about 4 kn with correlated fix noise."""

    name = "gps"
    radius_m = 400.0

    def __init__(self, seed: int, hz: float, origin_lat: float, origin_lon: float) -> None:
        self.period_s = 1.0 / hz
        self._rng = _rng(seed, self.name)
        self._lat0, self._lon0 = origin_lat, origin_lon
        self._noise_x = _Ar1(self._rng, sigma=1.5, rho=0.9)
        self._noise_y = _Ar1(self._rng, sigma=1.5, rho=0.9)
        self._theta = 0.0  # angle around the patrol circle
        self._n = -1
        self._sats = 11
        self._sog = 0.0
        self._nx = self._ny = 0.0

    def _speed_kn(self, t: float) -> float:
        return 4.0 + 0.4 * math.sin(2 * math.pi * t / 300.0) + self._rng.gauss(0.0, 0.05)

    def sample(self, n: int) -> dict[str, float | int]:
        # The model is a random process, so samples must be drawn in order.
        while self._n < n:
            self._n += 1
            t = self._n * self.period_s
            self._sog = max(self._speed_kn(t), 0.0)
            self._theta += self._sog * KNOT_MS * self.period_s / self.radius_m
            self._nx, self._ny = self._noise_x.step(), self._noise_y.step()
            if self._rng.random() < 0.02:
                self._sats = min(14, max(8, self._sats + self._rng.choice((-1, 1))))
        x = self.radius_m * math.cos(self._theta) + self._nx
        y = self.radius_m * math.sin(self._theta) + self._ny
        lat = self._lat0 + y / M_PER_DEG_LAT
        lon = self._lon0 + x / (M_PER_DEG_LAT * math.cos(math.radians(self._lat0)))
        course = (90.0 - math.degrees(self._theta + math.pi / 2)) % 360.0  # tangent, compass bearing
        return {
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "sog_kn": round(self._sog, 2),
            "cog_deg": round(course, 1) % 360.0,
            "satellites": self._sats,
        }


class BatteryModel:
    """100 Ah pack drained by a ~9.5 A propulsion load.

    SoC follows coulomb counting from the simulated current, reported at 0.1 %
    resolution, so the reported value sits still for ~38 s between steps - a
    legitimately steady reading. Below 20 % the boat "docks" and charges at 20 A
    up to 90 %, so the demo never runs the pack flat.
    """

    name = "battery"
    capacity_ah = 100.0

    def __init__(self, seed: int, hz: float, initial_soc_pct: float) -> None:
        self.period_s = 1.0 / hz
        self._rng = _rng(seed, self.name)
        self._soc = initial_soc_pct
        self._charging = False
        self._n = -1
        self._current = 0.0
        self._temp = 27.5

    def sample(self, n: int) -> dict[str, float | int]:
        while self._n < n:
            self._n += 1
            t = self._n * self.period_s
            if self._charging:
                current = -20.0 + self._rng.gauss(0.0, 0.1)
            else:
                current = 9.5 + 0.8 * math.sin(2 * math.pi * t / 120.0) + self._rng.gauss(0.0, 0.15)
            self._soc -= current * self.period_s / (self.capacity_ah * 3600.0) * 100.0
            if self._soc <= 20.0:
                self._charging = True
            elif self._soc >= 90.0:
                self._charging = False
            self._current = current
            self._temp = 27.5 + 0.6 * math.sin(2 * math.pi * t / 1800.0) + self._rng.gauss(0.0, 0.03)
        ocv = 24.0 + 2.6 * self._soc / 100.0  # simple open-circuit voltage curve
        voltage = ocv - self._current * 0.025 + self._rng.gauss(0.0, 0.006)
        return {
            "soc_pct": round(self._soc, 1),
            "voltage_v": round(voltage, 2),
            "current_a": round(self._current, 2),
            "temp_c": round(self._temp, 1),
        }


class MotionModel:
    """IMU on a boat in a moderate swell: wave-driven roll/pitch/heave plus
    sensor noise several times larger than the reporting resolution, so two
    consecutive samples are never identical in normal operation."""

    name = "motion"
    _NOISE_SIGMA = (0.08, 0.06, 0.05, 0.015, 0.015, 0.02)  # per output, in its own unit

    def __init__(self, seed: int, hz: float) -> None:
        self.period_s = 1.0 / hz
        self._rng = _rng(seed, self.name)
        self._n = -1
        self._noise: tuple[float, ...] = (0.0,) * 6

    def sample(self, n: int) -> dict[str, float | int]:
        while self._n < n:  # draw noise in order so sample n is always the same
            self._n += 1
            self._noise = tuple(self._rng.gauss(0.0, s) for s in self._NOISE_SIGMA)
        t = n * self.period_s
        nr, np_, ny, nx, nyy, nz = self._noise
        w1, w2 = 2 * math.pi / 6.5, 2 * math.pi / 5.2  # dominant wave periods
        return {
            "roll_deg": round(4.0 * math.sin(w1 * t) + 1.5 * math.sin(2 * math.pi * t / 11.0 + 1.0) + nr, 2),
            "pitch_deg": round(2.0 * math.sin(w2 * t + 0.5) + np_, 2),
            "yaw_rate_dps": round(0.3 + 0.5 * math.sin(2 * math.pi * t / 9.0) + ny, 2),
            "accel_x_ms2": round(0.15 * math.sin(w2 * t) + nx, 3),
            "accel_y_ms2": round(0.30 * math.sin(w1 * t) + nyy, 3),
            "accel_z_ms2": round(9.81 + 0.6 * math.sin(w1 * t + 0.3) + nz, 3),
        }
