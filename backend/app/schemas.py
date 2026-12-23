"""Request and response contracts of the public API.

The same models are used for REST responses and WebSocket messages, so the
console sees one shape for a sensor no matter how it got it.
"""

from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Role = Literal["viewer", "operator"]
SensorId = Literal["gps", "battery", "motion"]


class RequestModel(BaseModel):
    """Requests reject unknown fields so typos fail loudly."""

    model_config = ConfigDict(extra="forbid")


# --- auth -------------------------------------------------------------------


class LoginRequest(RequestModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    username: str
    display_name: str
    role: Role


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - not a secret
    expires_at: datetime
    user: UserOut


# --- ingestion ----------------------------------------------------------------


class IngestReading(RequestModel):
    sensor_id: str = Field(min_length=1, max_length=32)
    seq: int = Field(ge=0, le=2**62)
    recorded_at: AwareDatetime  # timezone required: naive timestamps are rejected
    payload: dict[str, Any]


class IngestBatch(RequestModel):
    session_id: UUID
    readings: list[IngestReading] = Field(min_length=1, max_length=1000)


class RejectedReading(BaseModel):
    index: int
    sensor_id: str
    seq: int
    reason: str


class IngestResult(BaseModel):
    received_at: datetime
    accepted: int
    duplicates: int
    rejected: list[RejectedReading]


# --- sensors -----------------------------------------------------------------


class FieldOut(BaseModel):
    name: str
    label: str
    unit: str
    resolution: float


class ReadingOut(BaseModel):
    session_id: UUID
    seq: int
    recorded_at: datetime
    received_at: datetime
    transport_delay_s: float
    values: dict[str, float | int]


class CheckOut(BaseModel):
    condition: Literal["active", "clear", "unknown"]
    reason: str | None
    details: dict[str, Any]


class CountersOut(BaseModel):
    readings: int
    late: int
    out_of_order: int
    duplicates: int


class SensorOut(BaseModel):
    id: str
    name: str
    kind: str
    description: str
    expected_hz: float
    fields: list[FieldOut]
    chart_fields: list[str]
    state: Literal["unknown", "healthy", "silent", "frozen", "delayed"]
    trusted: bool = Field(description="True only when the state is healthy: the value is live and plausible.")
    explanation: str
    latest: ReadingOut | None = Field(description="Newest reading by recorded_at (the last known value).")
    age_s: float | None = Field(description="now - latest.recorded_at")
    last_received_at: datetime | None
    since_last_arrival_s: float | None = Field(description="now - last_received_at")
    last_on_time_at: datetime | None = Field(description="Arrival time of the last reading that was not late.")
    checks: dict[str, CheckOut]
    thresholds: dict[str, Any]
    counters: CountersOut
    history_rev: int
    evaluated_at: datetime


class VesselOut(BaseModel):
    id: str
    name: str


class SensorsResponse(BaseModel):
    server_time: datetime
    vessel: VesselOut
    sensors: list[SensorOut]


class HistoryPoint(BaseModel):
    t: datetime = Field(description="Bucket centre, in recorded (measurement) time.")
    values: dict[str, float | None]
    count: int
    late: bool = Field(description="At least one reading in the bucket arrived late (backfilled).")


class HistoryResponse(BaseModel):
    sensor_id: str
    start: datetime
    end: datetime
    bucket_s: float
    fields: list[FieldOut]
    points: list[HistoryPoint]


# --- alerts -----------------------------------------------------------------


class AlertOut(BaseModel):
    id: int
    sensor_id: str
    sensor_name: str
    fault_type: Literal["silent", "frozen", "delayed"]
    severity: Literal["warning", "critical"]
    message: str
    details: dict[str, Any]
    detected_at: datetime
    resolved_at: datetime | None
    fault_active: bool = Field(description="True until the detector sees the fault clear for the hold time.")
    acknowledged: bool
    acknowledged_at: datetime | None
    acknowledged_by: str | None


class AlertsResponse(BaseModel):
    server_time: datetime
    open: list[AlertOut] = Field(description="Faults still active, newest first.")
    past: list[AlertOut] = Field(description="Recovered faults, newest first.")
    unacknowledged: int


class AcknowledgeResponse(BaseModel):
    alert: AlertOut
    message: str


# --- simulator ----------------------------------------------------------------


class FaultCommand(RequestModel):
    """Start or stop one simulated fault, or reset all of them.

    silent / frozen act on one sensor; link_drop acts on the whole radio link.
    """

    action: Literal["start", "stop", "reset"]
    fault: Literal["silent", "frozen", "link_drop"] | None = None
    sensor: SensorId | None = None

    @model_validator(mode="after")
    def _check_combination(self) -> Self:
        if self.action == "reset":
            if self.fault is not None or self.sensor is not None:
                raise ValueError("'reset' stops every fault; do not send 'fault' or 'sensor' with it")
            return self
        if self.fault is None:
            raise ValueError("'fault' is required for start/stop (one of: silent, frozen, link_drop)")
        if self.fault == "link_drop" and self.sensor is not None:
            raise ValueError("'link_drop' affects the whole link; do not send 'sensor'")
        if self.fault in ("silent", "frozen") and self.sensor is None:
            raise ValueError(f"'{self.fault}' needs a 'sensor' (one of: gps, battery, motion)")
        return self


# --- audit ---------------------------------------------------------------------


class AuditEventOut(BaseModel):
    id: int
    occurred_at: datetime
    username: str
    role: str
    action: str
    target: str | None
    outcome: str
    details: dict[str, Any]


class AuditResponse(BaseModel):
    events: list[AuditEventOut]


# --- live stream ------------------------------------------------------------------


class LiveAlerts(BaseModel):
    version: int = Field(description="Changes whenever any alert changes; clients re-fetch GET /alerts.")
    open: list[AlertOut]
    unacknowledged: int


class StateMessage(BaseModel):
    """Sent every broadcast interval. Always a complete snapshot, so a client
    that missed messages or reconnects is fully up to date with the next one."""

    type: Literal["state"] = "state"
    seq: int
    server_time: datetime
    vessel: VesselOut
    sensors: list[SensorOut]
    alerts: LiveAlerts
    simulator: dict[str, Any] | None
    clients: int
