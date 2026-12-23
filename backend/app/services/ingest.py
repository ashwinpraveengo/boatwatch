"""Telemetry ingestion: validate, store idempotently, then feed the detector.

Order matters: a reading reaches the detector only after it is committed, so
the console never reports something the database does not have.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import SensorReading
from app.detection.engine import Detector
from app.detection.types import Observation
from app.schemas import IngestBatch, IngestResult, RejectedReading
from app.sensors import SENSORS, PayloadError, validate_payload


@dataclass(frozen=True)
class _Row:
    sensor_id: str
    seq: int
    recorded_at: datetime
    payload: dict[str, float | int]


def check_timestamp(recorded_at: datetime, received_at: datetime, settings: Settings) -> str | None:
    """Return a rejection reason, or None if the timestamp is acceptable.

    Future timestamps beyond the allowed clock skew are rejected rather than
    clamped to "now": clamping would make a reading from a broken clock look
    perfectly fresh.
    """
    ahead = (recorded_at - received_at).total_seconds()
    if ahead > settings.max_future_skew_s:
        return (
            f"recorded_at is {ahead:.1f} s in the future (allowed clock skew {settings.max_future_skew_s:g} s); "
            "check the sensor clock"
        )
    if -ahead > settings.max_reading_age_s:
        return f"recorded_at is older than the {settings.max_reading_age_s / 3600:g} h acceptance window"
    return None


async def ingest_batch(
    session_factory: async_sessionmaker[AsyncSession],
    detector: Detector,
    settings: Settings,
    batch: IngestBatch,
    received_at: datetime,
) -> IngestResult:
    rejected: list[RejectedReading] = []
    rows: list[_Row] = []
    seen: set[tuple[str, int]] = set()
    duplicates_by_sensor: Counter[str] = Counter()

    for index, r in enumerate(batch.readings):
        spec = SENSORS.get(r.sensor_id)
        reason: str | None = None
        values: dict[str, float | int] = {}
        if spec is None:
            reason = f"unknown sensor '{r.sensor_id}' (known: {', '.join(SENSORS)})"
        else:
            try:
                values = validate_payload(spec, r.payload)
            except PayloadError as exc:
                reason = f"invalid payload: {exc}"
            else:
                reason = check_timestamp(r.recorded_at, received_at, settings)
        if reason is not None:
            rejected.append(RejectedReading(index=index, sensor_id=r.sensor_id, seq=r.seq, reason=reason))
            continue
        key = (r.sensor_id, r.seq)
        if key in seen:  # repeated inside this same batch
            duplicates_by_sensor[r.sensor_id] += 1
            continue
        seen.add(key)
        rows.append(_Row(r.sensor_id, r.seq, r.recorded_at, values))

    observations: list[Observation] = []
    if rows:
        async with session_factory() as session, session.begin():
            result = await session.execute(
                insert(SensorReading)
                .values(
                    [
                        {
                            "sensor_id": row.sensor_id,
                            "session_id": batch.session_id,
                            "seq": row.seq,
                            "recorded_at": row.recorded_at,
                            "received_at": received_at,
                            "payload": row.payload,
                        }
                        for row in rows
                    ]
                )
                # Same (sensor, session, seq) already stored: a replay or a retry.
                .on_conflict_do_nothing(constraint="uq_reading_identity")
                .returning(SensorReading.id, SensorReading.sensor_id, SensorReading.seq)
            )
            inserted = {(sensor_id, seq): rid for rid, sensor_id, seq in result.all()}
        for row in rows:
            rid = inserted.get((row.sensor_id, row.seq))
            if rid is None:
                duplicates_by_sensor[row.sensor_id] += 1
                continue
            observations.append(
                Observation(
                    reading_id=rid,
                    sensor_id=row.sensor_id,
                    session_id=batch.session_id,
                    seq=row.seq,
                    recorded_at=row.recorded_at,
                    received_at=received_at,
                    payload=row.payload,
                )
            )

    detector.observe_many(observations)
    for sensor_id, count in duplicates_by_sensor.items():
        detector.count_duplicates(sensor_id, count)

    return IngestResult(
        received_at=received_at,
        accepted=len(observations),
        duplicates=sum(duplicates_by_sensor.values()),
        rejected=rejected,
    )
