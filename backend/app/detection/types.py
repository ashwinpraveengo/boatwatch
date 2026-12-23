"""Value types shared by the detector, the alert manager and the API."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


class FaultType(StrEnum):
    SILENT = "silent"
    FROZEN = "frozen"
    DELAYED = "delayed"


class Condition(StrEnum):
    """Outcome of one fault check.

    UNKNOWN means "not enough evidence either way". It never opens an alert and
    never resolves one: recovery requires positive evidence (CLEAR).
    """

    ACTIVE = "active"
    CLEAR = "clear"
    UNKNOWN = "unknown"


class SensorState(StrEnum):
    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    SILENT = "silent"
    FROZEN = "frozen"
    DELAYED = "delayed"


# When several faults are active at once the sensor shows the most severe one;
# every individual check is still reported and alerted separately.
STATE_PRECEDENCE: tuple[FaultType, ...] = (FaultType.SILENT, FaultType.FROZEN, FaultType.DELAYED)


@dataclass(frozen=True, slots=True)
class Observation:
    """A stored reading, as the detector sees it."""

    reading_id: int
    sensor_id: str
    session_id: UUID
    seq: int
    recorded_at: datetime  # when the sensor measured it (sensor clock)
    received_at: datetime  # when the API accepted it (server clock)
    payload: Mapping[str, Any]

    @property
    def transport_delay_s(self) -> float:
        return (self.received_at - self.recorded_at).total_seconds()

    def order_key(self) -> tuple[datetime, int]:
        """Deterministic ordering: measurement time, then insertion order."""
        return (self.recorded_at, self.reading_id)


@dataclass(frozen=True, slots=True)
class Check:
    condition: Condition
    reason: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Counters:
    readings: int = 0
    late: int = 0
    out_of_order: int = 0
    duplicates: int = 0


@dataclass(frozen=True, slots=True)
class Assessment:
    """Everything the console needs to decide whether a sensor can be trusted."""

    sensor_id: str
    evaluated_at: datetime
    state: SensorState
    explanation: str
    checks: Mapping[FaultType, Check]
    latest: Observation | None
    last_received_at: datetime | None
    last_on_time_at: datetime | None
    counters: Counters
    history_rev: int

    @property
    def age_s(self) -> float | None:
        """Age of the newest measurement: now - recorded_at."""
        if self.latest is None:
            return None
        return (self.evaluated_at - self.latest.recorded_at).total_seconds()

    @property
    def since_last_arrival_s(self) -> float | None:
        if self.last_received_at is None:
            return None
        return (self.evaluated_at - self.last_received_at).total_seconds()
