"""Read-side queries over sensor_readings."""

from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.detection.types import Observation
from app.schemas import HistoryPoint, HistoryResponse
from app.sensors import SensorSpec
from app.services.views import field_views

# One index probe per sensor (LATERAL ... LIMIT 1 on ix_readings_sensor_recorded)
# instead of scanning the whole table for the newest row.
_LATEST_SQL = text(
    """
    SELECT r.id, r.sensor_id, r.session_id, r.seq, r.recorded_at, r.received_at, r.payload
    FROM sensors s
    CROSS JOIN LATERAL (
        SELECT * FROM sensor_readings sr
        WHERE sr.sensor_id = s.id
        ORDER BY sr.recorded_at DESC, sr.id DESC
        LIMIT 1
    ) r
    """
)


async def latest_per_sensor(session: AsyncSession) -> dict[str, Observation]:
    rows = (await session.execute(_LATEST_SQL)).all()
    return {
        row.sensor_id: Observation(
            reading_id=row.id,
            sensor_id=row.sensor_id,
            session_id=row.session_id,
            seq=row.seq,
            recorded_at=row.recorded_at,
            received_at=row.received_at,
            payload=row.payload,
        )
        for row in rows
    }


async def history(
    session: AsyncSession, spec: SensorSpec, end: datetime, seconds: float, max_points: int
) -> HistoryResponse:
    """Bucketed history over recorded_at (measurement time), oldest first.

    Buckets with no readings are simply absent, so the chart shows a gap
    instead of drawing a line through time when no data existed. A bucket is
    marked `late` if any reading in it arrived after the delay limit, which lets
    the chart show backfilled data differently from data that arrived live.
    """
    start = end - timedelta(seconds=seconds)
    bucket_s = max(seconds / max_points, spec.period_s)
    # Field names come from the sensor catalogue, but are still bound as
    # parameters rather than formatted into the SQL.
    averages = ", ".join(f"avg((payload->>CAST(:f{i} AS text))::float8) AS v{i}" for i in range(len(spec.chart_fields)))
    sql = text(
        f"""
        SELECT floor(extract(epoch FROM (recorded_at - CAST(:start AS timestamptz)))::float8
                     / CAST(:bucket AS float8))::int AS b,
               count(*) AS n,
               max(extract(epoch FROM (received_at - recorded_at)))::float8 AS max_delay,
               {averages}
        FROM sensor_readings
        WHERE sensor_id = :sensor
          AND recorded_at >= CAST(:start AS timestamptz) AND recorded_at <= CAST(:end AS timestamptz)
        GROUP BY b
        ORDER BY b
        """
    )
    params: dict[str, object] = {"start": start, "end": end, "bucket": bucket_s, "sensor": spec.id}
    params.update({f"f{i}": name for i, name in enumerate(spec.chart_fields)})
    rows = (await session.execute(sql, params)).all()
    points = [
        HistoryPoint(
            t=start + timedelta(seconds=(row.b + 0.5) * bucket_s),
            values={
                name: None if getattr(row, f"v{i}") is None else round(getattr(row, f"v{i}"), 6)
                for i, name in enumerate(spec.chart_fields)
            },
            count=row.n,
            late=row.max_delay is not None and float(row.max_delay) > spec.delayed_after_s,
        )
        for row in rows
    ]
    chart_fields = set(spec.chart_fields)
    return HistoryResponse(
        sensor_id=spec.id,
        start=start,
        end=end,
        bucket_s=round(bucket_s, 6),
        fields=[f for f in field_views(spec) if f.name in chart_fields],
        points=points,
    )


async def purge_older_than(session: AsyncSession, sensor_id: str, cutoff: datetime, batch: int = 20000) -> int:
    """Delete one batch of readings recorded before `cutoff` (retention).

    Works per sensor so the (sensor_id, recorded_at) index can find the rows,
    and in bounded batches so one purge never holds a huge transaction.
    """
    result = await session.execute(
        text(
            """
            DELETE FROM sensor_readings WHERE id IN (
                SELECT id FROM sensor_readings
                WHERE sensor_id = :sensor AND recorded_at < :cutoff
                LIMIT :batch
            )
            """
        ),
        {"sensor": sensor_id, "cutoff": cutoff, "batch": batch},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
