"""Freeze rules: why a steady battery is fine but a steady motion sensor is not."""

import random

import pytest

from app.detection.freeze import ChargeTracker, ExactRepeatTracker
from app.detection.types import Condition
from app.sensors import BATTERY, GPS, MOTION, ChargeFreeze, ExactRepeatFreeze
from tests.helpers import FROZEN_MOTION, at, battery_payload, gps_payload, motion_payload


def _repeat_rule(rule: object) -> ExactRepeatFreeze:
    assert isinstance(rule, ExactRepeatFreeze)
    return rule


def _charge_rule(rule: object) -> ChargeFreeze:
    assert isinstance(rule, ChargeFreeze)
    return rule


MOTION_RULE = _repeat_rule(MOTION.freeze)
GPS_RULE = _repeat_rule(GPS.freeze)
BATTERY_RULE = _charge_rule(BATTERY.freeze)


def feed_motion(tracker: ExactRepeatTracker, start_s: float, samples: list[dict[str, float]]) -> float:
    t = start_s
    for p in samples:
        tracker.observe(at(t), p)
        t += 0.05
    return t


class TestMotionFreeze:
    def test_normal_jitter_is_never_frozen(self) -> None:
        rng = random.Random(7)
        tracker = ExactRepeatTracker(MOTION_RULE, "Motion")
        for i in range(20 * 600):  # ten minutes at 20 Hz
            tracker.observe(at(i * 0.05), motion_payload(rng))
            assert tracker.check().condition is not Condition.ACTIVE
        assert tracker.check().condition is Condition.CLEAR

    def test_identical_samples_become_frozen_at_exactly_twenty(self) -> None:
        tracker = ExactRepeatTracker(MOTION_RULE, "Motion")
        rng = random.Random(1)
        t = feed_motion(tracker, 0.0, [motion_payload(rng) for _ in range(10)])
        # 19 identical samples (0.90 s span): not yet.
        t = feed_motion(tracker, t, [FROZEN_MOTION] * 19)
        assert tracker.check().condition is Condition.CLEAR
        # The 20th identical sample spans 0.95 s: frozen.
        feed_motion(tracker, t, [FROZEN_MOTION])
        check = tracker.check()
        assert check.condition is Condition.ACTIVE
        assert check.details["repeat_count"] == 20
        assert "identical for 20 consecutive readings" in (check.reason or "")

    def test_one_axis_changing_by_one_resolution_step_breaks_the_run(self) -> None:
        tracker = ExactRepeatTracker(MOTION_RULE, "Motion")
        rng = random.Random(2)
        t = feed_motion(tracker, 0.0, [motion_payload(rng) for _ in range(5)])
        nudged = dict(FROZEN_MOTION, accel_z_ms2=FROZEN_MOTION["accel_z_ms2"] + 0.001)
        samples = [FROZEN_MOTION if i % 2 else nudged for i in range(60)]
        feed_motion(tracker, t, samples)
        assert tracker.check().condition is Condition.CLEAR

    def test_recovers_as_soon_as_values_vary(self) -> None:
        tracker = ExactRepeatTracker(MOTION_RULE, "Motion")
        rng = random.Random(3)
        t = feed_motion(tracker, 0.0, [motion_payload(rng) for _ in range(5)])
        t = feed_motion(tracker, t, [FROZEN_MOTION] * 40)
        assert tracker.check().condition is Condition.ACTIVE
        feed_motion(tracker, t, [motion_payload(rng)])
        assert tracker.check().condition is Condition.CLEAR

    def test_frozen_from_the_very_first_sample_is_still_detected(self) -> None:
        tracker = ExactRepeatTracker(MOTION_RULE, "Motion")
        feed_motion(tracker, 0.0, [FROZEN_MOTION] * 5)
        assert tracker.check().condition is Condition.UNKNOWN  # no change seen yet, not long enough
        feed_motion(tracker, 0.25, [FROZEN_MOTION] * 15)
        assert tracker.check().condition is Condition.ACTIVE


class TestGpsFreeze:
    def test_moving_boat_never_frozen(self) -> None:
        tracker = ExactRepeatTracker(GPS_RULE, "GPS")
        for i in range(600):
            tracker.observe(at(i), gps_payload(i))
            assert tracker.check().condition is not Condition.ACTIVE

    def test_fix_repeated_while_reporting_speed_is_frozen_after_five_seconds(self) -> None:
        tracker = ExactRepeatTracker(GPS_RULE, "GPS")
        for i in range(10):
            tracker.observe(at(i), gps_payload(i))
        stuck = gps_payload(9)  # the fix last reported at t=9 keeps repeating
        for i in range(10, 14):  # t=9..13: 5 identical fixes over 4 s - not yet
            tracker.observe(at(i), stuck)
            assert tracker.check().condition is Condition.CLEAR, i
        tracker.observe(at(14), stuck)  # t=9..14: 6 fixes over 5 s
        check = tracker.check()
        assert check.condition is Condition.ACTIVE
        assert check.details["repeat_count"] == 6

    def test_stationary_boat_reporting_zero_speed_is_not_frozen(self) -> None:
        """A receiver that pins its position while stopped is behaving correctly."""
        tracker = ExactRepeatTracker(GPS_RULE, "GPS")
        tracker.observe(at(0), gps_payload(0))
        anchored = gps_payload(1, sog_kn=0.0)
        for i in range(1, 120):
            tracker.observe(at(i), anchored)
        assert tracker.check().condition is Condition.CLEAR


class TestBatteryFreeze:
    def test_steady_soc_while_idle_is_normal_forever(self) -> None:
        """Idle battery: identical readings for an hour are physically expected."""
        tracker = ChargeTracker(BATTERY_RULE, "Battery")
        tracker.observe(at(0), battery_payload(80.0, 0.0))
        tracker.observe(at(1), battery_payload(80.1, 0.0))  # one earlier change
        for i in range(2, 3600):
            tracker.observe(at(i), battery_payload(80.1, 0.0))
        assert tracker.check().condition is Condition.CLEAR

    def test_soc_steady_between_steps_under_load_is_normal(self) -> None:
        """At 9.6 A a 100 Ah pack needs 37.5 s per 0.1 % step; SoC sits still in between."""
        tracker = ChargeTracker(BATTERY_RULE, "Battery")
        soc, charge = 87.3, 0.0
        for i in range(600):
            tracker.observe(at(i), battery_payload(round(soc, 1), 9.6))
            assert tracker.check().condition is not Condition.ACTIVE, i
            charge += 9.6
            if charge >= 360.0:  # one 0.1 % step of a 100 Ah pack
                charge -= 360.0
                soc -= 0.1

    def test_soc_stuck_while_drawing_current_is_frozen(self) -> None:
        tracker = ChargeTracker(BATTERY_RULE, "Battery")
        tracker.observe(at(0), battery_payload(87.4, 9.6))
        tracker.observe(at(1), battery_payload(87.3, 9.6))  # change seen; run starts at t=1
        # Two steps = 720 A*s; at 9.6 A that is 75 s after the run started.
        for i in range(2, 76):
            tracker.observe(at(i), battery_payload(87.3, 9.6))
            assert tracker.check().condition is Condition.CLEAR, i
        tracker.observe(at(76), battery_payload(87.3, 9.6))
        check = tracker.check()
        assert check.condition is Condition.ACTIVE
        assert check.details["expected_steps"] == pytest.approx(2.0, abs=0.01)

    def test_charging_current_counts_too(self) -> None:
        tracker = ChargeTracker(BATTERY_RULE, "Battery")
        tracker.observe(at(0), battery_payload(50.0, -20.0))
        tracker.observe(at(1), battery_payload(50.1, -20.0))
        for i in range(2, 40):  # 20 A * 38 s = 760 A*s > 720, span 38 s >= 30 s
            tracker.observe(at(i), battery_payload(50.1, -20.0))
        assert tracker.check().condition is Condition.ACTIVE

    def test_minimum_span_protects_against_huge_currents(self) -> None:
        tracker = ChargeTracker(BATTERY_RULE, "Battery")
        tracker.observe(at(0), battery_payload(50.0, 150.0))
        tracker.observe(at(1), battery_payload(50.1, 150.0))
        for i in range(2, 25):  # 150 A * 23 s = 3450 A*s, but only 23 s
            tracker.observe(at(i), battery_payload(50.1, 150.0))
        assert tracker.check().condition is Condition.CLEAR
