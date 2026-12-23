"""Conversions from internal objects to API models."""

from app.db.models import Alert
from app.detection.types import Assessment, SensorState
from app.schemas import AlertOut, CheckOut, CountersOut, FieldOut, ReadingOut, SensorOut
from app.sensors import SENSORS, SensorSpec


def field_views(spec: SensorSpec) -> list[FieldOut]:
    return [FieldOut(name=f.name, label=f.label, unit=f.unit, resolution=f.resolution) for f in spec.fields]


def sensor_view(a: Assessment) -> SensorOut:
    spec = SENSORS[a.sensor_id]
    latest = a.latest
    return SensorOut(
        id=spec.id,
        name=spec.name,
        kind=spec.kind,
        description=spec.description,
        expected_hz=spec.expected_hz,
        fields=field_views(spec),
        chart_fields=list(spec.chart_fields),
        state=a.state.value,
        trusted=a.state is SensorState.HEALTHY,
        explanation=a.explanation,
        latest=None
        if latest is None
        else ReadingOut(
            session_id=latest.session_id,
            seq=latest.seq,
            recorded_at=latest.recorded_at,
            received_at=latest.received_at,
            transport_delay_s=round(latest.transport_delay_s, 3),
            values=dict(latest.payload),
        ),
        age_s=None if a.age_s is None else round(a.age_s, 3),
        last_received_at=a.last_received_at,
        since_last_arrival_s=None if a.since_last_arrival_s is None else round(a.since_last_arrival_s, 3),
        last_on_time_at=a.last_on_time_at,
        checks={
            fault.value: CheckOut(condition=c.condition.value, reason=c.reason, details=dict(c.details))
            for fault, c in a.checks.items()
        },
        thresholds=spec.thresholds(),
        counters=CountersOut(
            readings=a.counters.readings,
            late=a.counters.late,
            out_of_order=a.counters.out_of_order,
            duplicates=a.counters.duplicates,
        ),
        history_rev=a.history_rev,
        evaluated_at=a.evaluated_at,
    )


def alert_view(alert: Alert) -> AlertOut:
    spec = SENSORS.get(alert.sensor_id)
    return AlertOut(
        id=alert.id,
        sensor_id=alert.sensor_id,
        sensor_name=spec.name if spec else alert.sensor_id,
        fault_type=alert.fault_type,
        severity=alert.severity,
        message=alert.message,
        details=alert.details or {},
        detected_at=alert.detected_at,
        resolved_at=alert.resolved_at,
        fault_active=alert.resolved_at is None,
        acknowledged=alert.acknowledged_at is not None,
        acknowledged_at=alert.acknowledged_at,
        acknowledged_by=alert.acknowledged_by_username,
    )
