"""Freeze trackers: one rule, parameterised per sensor.

The question every tracker answers is the same: "has this value stayed the
same for longer than this sensor can plausibly stay the same?" What
"plausibly" means differs per sensor, which is why there are two trackers.

Trackers only ever see readings in measurement order (the monitor filters out
late, out-of-order readings) and they reason over recorded_at, so the result
depends on the data, not on when the API happened to receive it.

Comparisons use the raw stored values, never display-rounded ones: the UI may
show 87.3 % for both 87.31 and 87.34, but only bit-identical raw values count
as a repeat.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol

from app.detection.types import Check, Condition
from app.sensors import ChargeFreeze, ExactRepeatFreeze, FreezeRule


class FreezeTracker(Protocol):
    def observe(self, recorded_at: datetime, payload: Mapping[str, Any]) -> None: ...
    def check(self) -> Check: ...


class ExactRepeatTracker:
    """Tracks the current run of identical values (used for motion and GPS)."""

    def __init__(self, rule: ExactRepeatFreeze, sensor_name: str) -> None:
        self._rule = rule
        self._name = sensor_name
        self._key: tuple[Any, ...] | None = None
        self._run_start: datetime | None = None
        self._run_last: datetime | None = None
        self._run_count = 0
        # Lowest "moving" value seen during the run (e.g. GPS speed over ground).
        self._run_min_moving: float | None = None
        # True once we have seen the value change at least once. Until then we
        # cannot claim the sensor is varying, only that it has not been frozen
        # for long enough yet.
        self._seen_change = False

    def observe(self, recorded_at: datetime, payload: Mapping[str, Any]) -> None:
        key = tuple(payload[f] for f in self._rule.fields)
        moving = payload[self._rule.moving_field] if self._rule.moving_field else None
        if key == self._key:
            self._run_count += 1
            self._run_last = recorded_at
            if moving is not None and self._run_min_moving is not None:
                self._run_min_moving = min(self._run_min_moving, moving)
            return
        if self._key is not None:
            self._seen_change = True
        self._key = key
        self._run_start = self._run_last = recorded_at
        self._run_count = 1
        self._run_min_moving = moving

    def check(self) -> Check:
        if self._key is None or self._run_start is None or self._run_last is None:
            return Check(Condition.UNKNOWN, "no readings yet")
        span = (self._run_last - self._run_start).total_seconds()
        rule = self._rule
        long_enough = self._run_count >= rule.min_count and span >= rule.min_span_s
        should_move = rule.moving_field is None or (
            self._run_min_moving is not None and self._run_min_moving >= rule.moving_min
        )
        details = {
            "repeat_count": self._run_count,
            "repeat_span_s": round(span, 3),
            "since": self._run_start.isoformat(),
        }
        if long_enough and should_move:
            if rule.moving_field:
                reason = (
                    f"{self._name} position identical for {self._run_count} fixes over {span:.1f} s "
                    f"while reporting {self._run_min_moving:g} kn or more; a moving boat cannot hold "
                    f"the exact same fix."
                )
            else:
                reason = (
                    f"{self._name} values identical for {self._run_count} consecutive readings over "
                    f"{span:.2f} s; a working unit always shows sensor noise."
                )
            return Check(Condition.ACTIVE, reason, details)
        # Clear if we have seen the value change, or if the sensor itself says it
        # should not be changing (a GPS reporting ~0 kn may hold its fix).
        if self._seen_change or not should_move:
            return Check(Condition.CLEAR, None, details)
        return Check(Condition.UNKNOWN, "value has not changed yet since monitoring started", details)


class ChargeTracker:
    """Battery rule: SoC must move once enough charge has flowed.

    Integrates |current| over measurement time since SoC last changed
    (trapezoidal rule). A steady SoC is normal when the battery is idle or
    between two 0.1 % steps; it is only suspicious once the battery itself
    reports having delivered `steps` SoC steps' worth of charge.
    """

    def __init__(self, rule: ChargeFreeze, sensor_name: str) -> None:
        self._rule = rule
        self._name = sensor_name
        self._soc: float | None = None
        self._run_start: datetime | None = None
        self._last_at: datetime | None = None
        self._last_current: float = 0.0
        self._charge_as = 0.0
        self._seen_change = False

    def observe(self, recorded_at: datetime, payload: Mapping[str, Any]) -> None:
        soc = payload[self._rule.soc_field]
        current = abs(payload[self._rule.current_field])
        if self._soc is None or soc != self._soc:
            if self._soc is not None:
                self._seen_change = True
            self._soc = soc
            self._run_start = recorded_at
            self._charge_as = 0.0
        elif self._last_at is not None:
            dt = (recorded_at - self._last_at).total_seconds()
            if dt > 0:
                self._charge_as += 0.5 * (self._last_current + current) * dt
        self._last_at = recorded_at
        self._last_current = current

    def check(self) -> Check:
        if self._soc is None or self._run_start is None or self._last_at is None:
            return Check(Condition.UNKNOWN, "no readings yet")
        rule = self._rule
        span = (self._last_at - self._run_start).total_seconds()
        steps = self._charge_as / rule.step_charge_as
        details = {
            "soc_pct": self._soc,
            "unchanged_for_s": round(span, 1),
            "charge_as": round(self._charge_as, 1),
            "expected_steps": round(steps, 2),
            "since": self._run_start.isoformat(),
        }
        if steps >= rule.steps and span >= rule.min_span_s:
            reason = (
                f"{self._name} state of charge stuck at {self._soc:g} % for {span:.0f} s while its own "
                f"current reading adds up to {self._charge_as:.0f} A*s, enough to lower it by "
                f"{steps:.1f} steps of {rule.soc_resolution_pct:g} %."
            )
            return Check(Condition.ACTIVE, reason, details)
        if self._seen_change:
            return Check(Condition.CLEAR, None, details)
        return Check(Condition.UNKNOWN, "state of charge has not changed yet since monitoring started", details)


def make_freeze_tracker(rule: FreezeRule, sensor_name: str) -> FreezeTracker:
    if isinstance(rule, ExactRepeatFreeze):
        return ExactRepeatTracker(rule, sensor_name)
    return ChargeTracker(rule, sensor_name)
