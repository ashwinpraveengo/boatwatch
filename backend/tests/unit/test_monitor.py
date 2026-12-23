"""SensorMonitor: silence, delay, ordering, startup and state precedence."""

import random

from app.detection.monitor import SensorMonitor
from app.detection.types import Condition, FaultType, SensorState
from app.sensors import BATTERY, GPS, MOTION
from tests.helpers import FROZEN_MOTION, at, battery_payload, gps_payload, motion_payload, obs

GRACE = 10.0


def gps_monitor(started_s: float = 0.0) -> SensorMonitor:
    return SensorMonitor(GPS, at(started_s), GRACE)


def feed_gps(m: SensorMonitor, start: int, end: int, delay: float = 0.05) -> None:
    for i in range(start, end):
        m.observe(obs("gps", i, gps_payload(i), received_s=i + delay, seq=i))


class TestStartup:
    def test_unknown_until_first_reading(self) -> None:
        m = gps_monitor()
        a = m.assess(at(1))
        assert a.state is SensorState.UNKNOWN
        assert a.checks[FaultType.SILENT].condition is Condition.UNKNOWN

    def test_never_reporting_sensor_is_silent_after_grace(self) -> None:
        m = gps_monitor()
        assert m.assess(at(GRACE - 0.1)).state is SensorState.UNKNOWN
        a = m.assess(at(GRACE + 0.1))
        assert a.state is SensorState.SILENT
        assert "since the console started" in a.explanation

    def test_healthy_once_readings_flow(self) -> None:
        m = gps_monitor()
        feed_gps(m, 0, 3)
        a = m.assess(at(2.5))
        assert a.state is SensorState.HEALTHY
        assert a.age_s is not None and abs(a.age_s - 0.5) < 1e-9

    def test_restored_state_waits_for_grace_before_judging(self) -> None:
        """After an API restart the last stored reading is old; do not cry 'silent' immediately."""
        m = gps_monitor(started_s=100)
        m.restore(obs("gps", 90, gps_payload(90), received_s=90.05))
        assert m.assess(at(101)).state is SensorState.UNKNOWN
        # Stream resumes within grace -> healthy, no silence alert in between.
        feed_gps(m, 102, 105)
        assert m.assess(at(104.5)).state is SensorState.HEALTHY

    def test_restored_state_becomes_silent_if_stream_never_resumes(self) -> None:
        m = gps_monitor(started_s=100)
        m.restore(obs("gps", 90, gps_payload(90), received_s=90.05))
        assert m.assess(at(100 + GRACE + 0.1)).state is SensorState.SILENT


class TestSilence:
    def test_threshold_boundary_uses_arrival_time(self) -> None:
        m = gps_monitor()
        feed_gps(m, 0, 10)  # last arrival at t=9.05
        assert m.assess(at(9.05 + GPS.silent_after_s)).checks[FaultType.SILENT].condition is Condition.CLEAR
        a = m.assess(at(9.05 + GPS.silent_after_s + 0.001))
        assert a.state is SensorState.SILENT
        assert a.checks[FaultType.SILENT].details["limit_s"] == GPS.silent_after_s

    def test_detected_without_any_new_message(self) -> None:
        """Silence is a function of the clock alone: the watchdog calls assess()."""
        m = SensorMonitor(MOTION, at(0), GRACE)
        rng = random.Random(0)
        for i in range(40):
            m.observe(obs("motion", i * 0.05, motion_payload(rng), seq=i))
        last_arrival = 39 * 0.05 + 0.05
        assert m.assess(at(last_arrival + MOTION.silent_after_s)).state is SensorState.HEALTHY
        assert m.assess(at(last_arrival + MOTION.silent_after_s + 0.01)).state is SensorState.SILENT

    def test_age_keeps_growing_while_silent(self) -> None:
        m = gps_monitor()
        feed_gps(m, 0, 5)
        a1, a2 = m.assess(at(10)), m.assess(at(20))
        assert a1.latest == a2.latest  # still the last known value...
        assert a2.age_s is not None and a1.age_s is not None and a2.age_s - a1.age_s == 10  # ...getting older

    def test_recovers_when_readings_arrive_again(self) -> None:
        m = gps_monitor()
        feed_gps(m, 0, 5)
        assert m.assess(at(10)).state is SensorState.SILENT
        feed_gps(m, 10, 11)
        assert m.assess(at(10.5)).state is SensorState.HEALTHY

    def test_old_readings_do_not_end_silence(self) -> None:
        """Regression: a backlog of readings older than the live value used to
        clear SILENT (and resolve its alert) although the sensor was still dead."""
        m = gps_monitor()
        feed_gps(m, 0, 20)  # live until t=19, then nothing new
        assert m.assess(at(25)).state is SensorState.SILENT
        # Old readings (recorded t=0..9, already superseded) keep arriving at t=25..34.
        for k in range(10):
            m.observe(obs("gps", k, gps_payload(k), received_s=25 + k, seq=100 + k))
            silent = m.assess(at(25.5 + k)).checks[FaultType.SILENT]
            assert silent.condition is Condition.ACTIVE
        assert "Only old readings are arriving" in (silent.reason or "")
        # A genuinely new value ends the silence.
        m.observe(obs("gps", 35, gps_payload(35), received_s=35.05, seq=35))
        assert m.assess(at(35.5)).checks[FaultType.SILENT].condition is Condition.CLEAR


class TestDelay:
    def test_old_reading_arriving_now_is_delayed_not_live(self) -> None:
        m = gps_monitor()
        feed_gps(m, 0, 20)
        # A reading recorded at t=5 arrives at t=20: 15 s transport delay, and it
        # is older than the newest value, so it must not replace it.
        newest = m.latest
        m.observe(obs("gps", 5.5, gps_payload(5.5), received_s=20.0, seq=999))
        a = m.assess(at(20.1))
        assert a.state is SensorState.DELAYED
        assert a.latest == newest
        assert a.counters.out_of_order == 1
        assert a.history_rev == 1
        assert a.checks[FaultType.DELAYED].details["max_delay_s"] == 14.5

    def test_delay_threshold_boundary(self) -> None:
        m = gps_monitor()
        m.observe(obs("gps", 0, gps_payload(0), received_s=GPS.delayed_after_s))  # exactly at limit: fine
        assert m.assess(at(2.1)).checks[FaultType.DELAYED].condition is Condition.CLEAR
        m.observe(obs("gps", 1, gps_payload(1), received_s=1 + GPS.delayed_after_s + 0.01, seq=1))
        assert m.assess(at(3.1)).checks[FaultType.DELAYED].condition is Condition.ACTIVE

    def test_delay_clears_only_after_on_time_readings_resume(self) -> None:
        m = gps_monitor()
        feed_gps(m, 0, 5)
        for i in range(5, 15):  # backlog: recorded 5..14, all arriving at t=30
            m.observe(obs("gps", i, gps_payload(i), received_s=30.0, seq=i))
        assert m.assess(at(30.5)).state is SensorState.DELAYED
        # Late arrivals stop but nothing on time yet: still not trusted.
        assert m.assess(at(34)).checks[FaultType.DELAYED].condition is Condition.UNKNOWN
        m.observe(obs("gps", 34, gps_payload(34), received_s=34.05, seq=34))
        assert m.assess(at(34.1)).checks[FaultType.DELAYED].condition is Condition.CLEAR

    def test_live_first_replay_keeps_live_value(self) -> None:
        """Live readings arrive first after a link drop, then the backlog trickles in."""
        m = gps_monitor()
        feed_gps(m, 0, 10)
        m.observe(obs("gps", 40, gps_payload(40), received_s=40.05, seq=40))  # live
        for i in range(10, 40):  # backlog, older than the live value
            m.observe(obs("gps", i, gps_payload(i), received_s=40.2, seq=i))
        a = m.assess(at(40.3))
        assert a.latest is not None and a.latest.seq == 40
        assert a.age_s is not None and abs(a.age_s - 0.3) < 1e-6
        assert a.state is SensorState.DELAYED
        assert a.counters.out_of_order == 30

    def test_equal_recorded_at_tie_break_is_insertion_order(self) -> None:
        m = gps_monitor()
        first = obs("gps", 1, gps_payload(1), seq=1)
        second = obs("gps", 1, gps_payload(1.5), seq=2)
        m.observe(first)
        m.observe(second)
        assert m.latest == second


class TestPrecedence:
    def test_silent_outranks_frozen(self) -> None:
        m = SensorMonitor(MOTION, at(0), GRACE)
        rng = random.Random(1)
        for i in range(5):
            m.observe(obs("motion", i * 0.05, motion_payload(rng), seq=i))
        for i in range(5, 40):
            m.observe(obs("motion", i * 0.05, FROZEN_MOTION, seq=i))
        frozen = m.assess(at(2.0))
        assert frozen.state is SensorState.FROZEN
        later = m.assess(at(10))
        assert later.state is SensorState.SILENT
        # The freeze is still reported: no new evidence has cleared it.
        assert later.checks[FaultType.FROZEN].condition is Condition.ACTIVE

    def test_frozen_sensor_has_fresh_timestamps_but_is_not_trusted(self) -> None:
        m = SensorMonitor(MOTION, at(0), GRACE)
        rng = random.Random(1)
        for i in range(5):
            m.observe(obs("motion", i * 0.05, motion_payload(rng), seq=i))
        for i in range(5, 60):
            m.observe(obs("motion", i * 0.05, FROZEN_MOTION, seq=i))
        a = m.assess(at(59 * 0.05 + 0.06))
        assert a.age_s is not None and a.age_s < 0.1  # looks fresh...
        assert a.state is SensorState.FROZEN  # ...but is not trusted

    def test_battery_steady_and_healthy(self) -> None:
        m = SensorMonitor(BATTERY, at(0), GRACE)
        for i in range(120):
            m.observe(obs("battery", i, battery_payload(64.2, 0.0), seq=i))
        assert m.assess(at(119.5)).state is SensorState.HEALTHY
