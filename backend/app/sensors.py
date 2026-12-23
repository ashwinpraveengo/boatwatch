"""Sensor catalogue: what each sensor reports, how often, and its detection limits.

This module is the single place where thresholds live. Changing a limit here
changes the detector, the values reported by GET /sensors and the seeded
`sensors` table. The reasoning behind each number is in docs/DESIGN.md.
"""

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """One measured quantity inside a reading payload."""

    name: str
    label: str
    unit: str
    minimum: float
    maximum: float
    resolution: float  # smallest step the sensor reports (quantisation)
    integer: bool = False


@dataclass(frozen=True, slots=True)
class ExactRepeatFreeze:
    """Frozen when the watched fields repeat bit-for-bit for too long.

    `moving_field`/`moving_min` make the rule conditional: the sensor is only
    expected to change while that field says it should (a GPS reporting speed
    over ground must report a changing position).
    """

    fields: tuple[str, ...]
    min_span_s: float
    min_count: int
    moving_field: str | None = None
    moving_min: float = 0.0

    def describe(self) -> str:
        text = f"{', '.join(self.fields)} identical for >= {self.min_count} readings spanning >= {self.min_span_s:g} s"
        if self.moving_field:
            text += f" while {self.moving_field} >= {self.moving_min:g}"
        return text


@dataclass(frozen=True, slots=True)
class ChargeFreeze:
    """Frozen when state of charge does not move although the battery's own
    current reading says enough charge has flowed to move it.

    One reporting step of SoC corresponds to `step_charge_as` ampere-seconds.
    We require `steps` steps' worth of charge (and at least `min_span_s`)
    before calling the value frozen, so a battery that is idle, or that is
    between two SoC steps, is never flagged.
    """

    soc_field: str
    current_field: str
    capacity_ah: float
    soc_resolution_pct: float
    steps: float
    min_span_s: float

    @property
    def step_charge_as(self) -> float:
        return self.soc_resolution_pct / 100.0 * self.capacity_ah * 3600.0

    def describe(self) -> str:
        return (
            f"{self.soc_field} unchanged while |{self.current_field}| integrates to "
            f">= {self.steps:g} x {self.step_charge_as:.0f} A*s "
            f"(one {self.soc_resolution_pct:g} % step of a {self.capacity_ah:g} Ah pack), "
            f"and >= {self.min_span_s:g} s"
        )


FreezeRule = ExactRepeatFreeze | ChargeFreeze


@dataclass(frozen=True, slots=True)
class SensorSpec:
    id: str
    kind: str
    name: str
    description: str
    expected_hz: float
    fields: tuple[FieldSpec, ...]
    silent_after_s: float  # no arrival for longer than this -> SILENT
    delayed_after_s: float  # received_at - recorded_at above this -> late reading
    delay_clear_s: float  # late arrivals must stop this long before DELAYED clears
    recovery_hold_s: float  # a fault must stay clear this long before its alert resolves
    freeze: FreezeRule
    chart_fields: tuple[str, ...] = ()  # plotted in the console history chart

    @property
    def period_s(self) -> float:
        return 1.0 / self.expected_hz

    def field(self, name: str) -> FieldSpec:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    def thresholds(self) -> dict[str, object]:
        return {
            "expected_period_s": round(self.period_s, 4),
            "silent_after_s": self.silent_after_s,
            "delayed_after_s": self.delayed_after_s,
            "delay_clear_s": self.delay_clear_s,
            "recovery_hold_s": self.recovery_hold_s,
            "frozen_rule": self.freeze.describe(),
        }


GPS = SensorSpec(
    id="gps",
    kind="gps",
    name="GPS",
    description="GNSS position fix, course and speed over ground",
    expected_hz=1.0,
    fields=(
        FieldSpec("lat", "Latitude", "deg", -90.0, 90.0, 1e-6),
        FieldSpec("lon", "Longitude", "deg", -180.0, 180.0, 1e-6),
        FieldSpec("sog_kn", "Speed over ground", "kn", 0.0, 60.0, 0.01),
        FieldSpec("cog_deg", "Course over ground", "deg", 0.0, 360.0, 0.1),
        FieldSpec("satellites", "Satellites", "", 0, 64, 1, integer=True),
    ),
    silent_after_s=3.0,
    delayed_after_s=2.0,
    delay_clear_s=3.0,
    recovery_hold_s=3.0,
    # Under way at >= 0.5 kn the boat moves >= 1.3 m in 5 s, i.e. >= 11 steps of
    # the 1e-6 deg (~0.11 m) resolution, so an unchanged fix is not plausible.
    freeze=ExactRepeatFreeze(fields=("lat", "lon"), min_span_s=5.0, min_count=6, moving_field="sog_kn", moving_min=0.5),
    chart_fields=("sog_kn",),
)

BATTERY = SensorSpec(
    id="battery",
    kind="battery",
    name="Battery",
    description="Battery management system: state of charge, voltage, current, temperature",
    expected_hz=1.0,
    fields=(
        FieldSpec("soc_pct", "State of charge", "%", 0.0, 100.0, 0.1),
        FieldSpec("voltage_v", "Voltage", "V", 0.0, 60.0, 0.01),
        # Positive current = discharging.
        FieldSpec("current_a", "Current", "A", -200.0, 200.0, 0.01),
        FieldSpec("temp_c", "Temperature", "°C", -40.0, 90.0, 0.1),
    ),
    silent_after_s=3.0,
    delayed_after_s=2.0,
    delay_clear_s=3.0,
    recovery_hold_s=3.0,
    freeze=ChargeFreeze(
        soc_field="soc_pct",
        current_field="current_a",
        capacity_ah=100.0,
        soc_resolution_pct=0.1,
        steps=2.0,
        min_span_s=30.0,
    ),
    chart_fields=("soc_pct",),
)

MOTION = SensorSpec(
    id="motion",
    kind="motion",
    name="Motion",
    description="Inertial motion unit: attitude, yaw rate and acceleration",
    expected_hz=20.0,
    fields=(
        FieldSpec("roll_deg", "Roll", "deg", -180.0, 180.0, 0.01),
        FieldSpec("pitch_deg", "Pitch", "deg", -90.0, 90.0, 0.01),
        FieldSpec("yaw_rate_dps", "Yaw rate", "deg/s", -500.0, 500.0, 0.01),
        FieldSpec("accel_x_ms2", "Accel X", "m/s²", -160.0, 160.0, 0.001),
        FieldSpec("accel_y_ms2", "Accel Y", "m/s²", -160.0, 160.0, 0.001),
        FieldSpec("accel_z_ms2", "Accel Z", "m/s²", -160.0, 160.0, 0.001),
    ),
    # The limits are set by the shared link, not by the 20 Hz rate. Readings
    # travel in 100 ms batches; on a busy laptop we measured whole-host delivery
    # stalls with no sample lost: 240k motion arrivals over 4.4 h had 10 gaps
    # > 1.0 s, 2 > 1.5 s (max 1.57 s) and none > 2.0 s. 0.5 s gave 7 false
    # alerts in 10 min under load and 1.5 s still gave 1, so motion is silent
    # after 2.0 s (40 periods) and uses the same 2 s late limit as the others.
    silent_after_s=2.0,
    delayed_after_s=2.0,
    delay_clear_s=1.0,
    recovery_hold_s=1.0,
    # A MEMS IMU always shows sensor noise. Six axes repeating exactly for 20
    # consecutive samples (1 s) does not happen to a working unit.
    freeze=ExactRepeatFreeze(
        fields=("roll_deg", "pitch_deg", "yaw_rate_dps", "accel_x_ms2", "accel_y_ms2", "accel_z_ms2"),
        min_span_s=0.95,
        min_count=20,
    ),
    chart_fields=("roll_deg", "pitch_deg"),
)

SENSORS: dict[str, SensorSpec] = {s.id: s for s in (GPS, BATTERY, MOTION)}


class PayloadError(ValueError):
    """A reading payload does not match its sensor's contract."""


def validate_payload(spec: SensorSpec, payload: object) -> dict[str, float | int]:
    """Check a payload against the sensor contract and return a clean copy.

    Rejects missing or unexpected fields, booleans, non-numbers, NaN/Infinity
    and values outside the physical range. Values are never clamped: a bad
    value is rejected with a reason instead of being made to look valid.
    """
    if not isinstance(payload, dict):
        raise PayloadError("payload must be a JSON object")
    expected = {f.name for f in spec.fields}
    missing = sorted(expected - payload.keys())
    extra = sorted(payload.keys() - expected)
    if missing:
        raise PayloadError(f"missing field(s): {', '.join(missing)}")
    if extra:
        raise PayloadError(f"unexpected field(s): {', '.join(extra)}")
    clean: dict[str, float | int] = {}
    for f in spec.fields:
        value = payload[f.name]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise PayloadError(f"{f.name} must be a number")
        if not math.isfinite(value):
            raise PayloadError(f"{f.name} must be finite (got {value})")
        if f.integer and not float(value).is_integer():
            raise PayloadError(f"{f.name} must be a whole number")
        if not f.minimum <= value <= f.maximum:
            raise PayloadError(f"{f.name}={value} is outside {f.minimum:g}..{f.maximum:g} {f.unit}".rstrip())
        clean[f.name] = int(value) if f.integer else float(value)
    return clean
