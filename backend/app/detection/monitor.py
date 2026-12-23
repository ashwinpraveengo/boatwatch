"""Per-sensor monitor: turns a stream of stored readings into a trust verdict.

State is bounded: the monitor keeps the newest reading, a few timestamps, one
freeze tracker and one late-arrival episode. Nothing grows with the number of
readings, so it can run for months without leaking memory.

Two clocks are involved and they are never mixed up:
  * recorded_at - when the sensor measured the value. Used for "how old is
    this value?" (age) and for freeze detection.
  * received_at - when the API accepted it. Used for "is the sensor still
    delivering new values?" (silence), because only the server clock can tell
    how long it has been waiting. Silence counts only arrivals that advanced
    the live value: a backlog of old readings proves the link works, not that
    the sensor is alive now.
Their difference, received_at - recorded_at, is the transport delay, used to
recognise old readings that arrive late (e.g. a backlog after a link drop).
"""

from dataclasses import dataclass, replace
from datetime import datetime

from app.detection.freeze import make_freeze_tracker
from app.detection.types import (
    STATE_PRECEDENCE,
    Assessment,
    Check,
    Condition,
    Counters,
    FaultType,
    Observation,
    SensorState,
)
from app.sensors import SensorSpec


@dataclass(slots=True)
class _LateEpisode:
    """A run of late arrivals. A new episode starts after a quiet gap."""

    started_at: datetime
    last_at: datetime
    count: int
    max_delay_s: float
    oldest_recorded_at: datetime


class SensorMonitor:
    def __init__(self, spec: SensorSpec, started_at: datetime, startup_grace_s: float) -> None:
        self.spec = spec
        self.started_at = started_at
        self.startup_grace_s = startup_grace_s
        self.latest: Observation | None = None
        self.last_received_at: datetime | None = None  # any stored reading (shown as "last arrival")
        # Arrival time of the newest value (the last reading that became `latest`).
        # Silence is measured from here, so old readings cannot keep a dead sensor alive.
        self.last_advanced_at: datetime | None = None
        self.last_on_time_at: datetime | None = None
        self.counters = Counters()
        # Incremented whenever a reading lands in the past (behind `latest`),
        # so clients know to re-fetch history for this sensor.
        self.history_rev = 0
        self._freeze = make_freeze_tracker(spec.freeze, spec.name)
        self._late: _LateEpisode | None = None

    # -- input ---------------------------------------------------------------

    def restore(self, latest: Observation) -> None:
        """Seed state after an API restart from the newest stored reading.

        The freeze tracker is deliberately not seeded: it needs fresh evidence.
        """
        self.latest = latest
        self.last_received_at = latest.received_at
        self.last_advanced_at = latest.received_at

    def observe(self, obs: Observation) -> bool:
        """Feed one newly stored (non-duplicate) reading.

        Returns True if the reading became the sensor's newest value. A reading
        older than the current newest one is history: it is counted, it can
        raise DELAYED, but it never replaces the live value and never feeds the
        freeze tracker.
        """
        self.counters.readings += 1
        if self.last_received_at is None or obs.received_at > self.last_received_at:
            self.last_received_at = obs.received_at

        delay = obs.transport_delay_s
        if delay > self.spec.delayed_after_s:
            self.counters.late += 1
            self._record_late(obs, delay)
        elif self.last_on_time_at is None or obs.received_at > self.last_on_time_at:
            self.last_on_time_at = obs.received_at

        if self.latest is None or obs.order_key() >= self.latest.order_key():
            self.latest = obs
            if self.last_advanced_at is None or obs.received_at > self.last_advanced_at:
                self.last_advanced_at = obs.received_at
            self._freeze.observe(obs.recorded_at, obs.payload)
            return True
        self.counters.out_of_order += 1
        self.history_rev += 1
        return False

    def _record_late(self, obs: Observation, delay: float) -> None:
        ep = self._late
        if ep is None or (obs.received_at - ep.last_at).total_seconds() > self.spec.delay_clear_s:
            self._late = _LateEpisode(obs.received_at, obs.received_at, 1, delay, obs.recorded_at)
            return
        ep.last_at = max(ep.last_at, obs.received_at)
        ep.count += 1
        ep.max_delay_s = max(ep.max_delay_s, delay)
        ep.oldest_recorded_at = min(ep.oldest_recorded_at, obs.recorded_at)

    # -- checks --------------------------------------------------------------

    def _in_grace(self, now: datetime) -> bool:
        return (now - self.started_at).total_seconds() < self.startup_grace_s

    def check_silent(self, now: datetime) -> Check:
        spec = self.spec
        if self.last_advanced_at is None:
            if self._in_grace(now):
                return Check(Condition.UNKNOWN, "waiting for the first reading")
            waited = (now - self.started_at).total_seconds()
            return Check(
                Condition.ACTIVE,
                f"No {spec.name} reading received since the console started {waited:.0f} s ago.",
                {"since_last_arrival_s": None, "limit_s": spec.silent_after_s},
            )
        if self._in_grace(now) and self.last_advanced_at < self.started_at:
            # Restored from before a restart: give the stream time to resume.
            return Check(Condition.UNKNOWN, "console restarted; waiting for the stream to resume")
        since = (now - self.last_advanced_at).total_seconds()
        details = {"since_new_value_s": round(since, 3), "limit_s": spec.silent_after_s}
        if since > spec.silent_after_s:
            only_old = self.last_received_at is not None and self.last_received_at > self.last_advanced_at
            return Check(
                Condition.ACTIVE,
                f"No new {spec.name} reading received for {since:.1f} s (expected every "
                f"{spec.period_s:g} s; silent after {spec.silent_after_s:g} s)."
                + (" Only old readings are arriving." if only_old else ""),
                details,
            )
        return Check(Condition.CLEAR, None, details)

    def check_delayed(self, now: datetime) -> Check:
        spec = self.spec
        ep = self._late
        if ep is not None and (now - ep.last_at).total_seconds() <= spec.delay_clear_s:
            return Check(
                Condition.ACTIVE,
                f"{ep.count} {spec.name} reading(s) arrived late, up to {ep.max_delay_s:.1f} s after they "
                f"were recorded (limit {spec.delayed_after_s:g} s). Old readings are kept as history "
                f"and never shown as the live value.",
                {
                    "late_readings": ep.count,
                    "max_delay_s": round(ep.max_delay_s, 3),
                    "oldest_recorded_at": ep.oldest_recorded_at.isoformat(),
                    "limit_s": spec.delayed_after_s,
                },
            )
        if self.last_on_time_at is not None and (ep is None or self.last_on_time_at > ep.last_at):
            return Check(Condition.CLEAR)
        if ep is None and self.last_on_time_at is None:
            return Check(Condition.UNKNOWN, "no readings yet")
        return Check(Condition.UNKNOWN, "late readings stopped; waiting for an on-time reading")

    # -- verdict -------------------------------------------------------------

    def assess(self, now: datetime) -> Assessment:
        checks = {
            FaultType.SILENT: self.check_silent(now),
            FaultType.FROZEN: self._freeze.check(),
            FaultType.DELAYED: self.check_delayed(now),
        }
        state, explanation = self._verdict(now, checks)
        return Assessment(
            sensor_id=self.spec.id,
            evaluated_at=now,
            state=state,
            explanation=explanation,
            checks=checks,
            latest=self.latest,
            last_received_at=self.last_received_at,
            last_on_time_at=self.last_on_time_at,
            counters=replace(self.counters),
            history_rev=self.history_rev,
        )

    def _verdict(self, now: datetime, checks: dict[FaultType, Check]) -> tuple[SensorState, str]:
        for fault in STATE_PRECEDENCE:
            check = checks[fault]
            if check.condition is Condition.ACTIVE:
                return SensorState(fault.value), check.reason or fault.value
        if self.latest is None:
            return SensorState.UNKNOWN, "Waiting for the first reading."
        if checks[FaultType.SILENT].condition is Condition.UNKNOWN:
            return SensorState.UNKNOWN, "Console restarted; confirming the stream before trusting it."
        age = (now - self.latest.recorded_at).total_seconds()
        return SensorState.HEALTHY, f"Live: newest reading {max(age, 0.0):.1f} s old and arriving on time."
