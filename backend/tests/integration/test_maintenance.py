"""Retention, health probe and startup restore."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import ManualClock
from tests.helpers import gps_payload
from tests.integration.conftest import Api, start_api


async def test_retention_deletes_only_readings_older_than_the_window(api: Api, engine: AsyncEngine) -> None:
    now = api.clock.now()
    session = uuid4()
    async with engine.begin() as conn:
        for seq, hours_ago in enumerate([30, 26, 23, 1]):
            recorded = now - timedelta(hours=hours_ago)
            await conn.execute(
                text(
                    "INSERT INTO sensor_readings (sensor_id, session_id, seq, recorded_at, received_at, payload) "
                    "VALUES ('gps', :s, :q, :r, :r, CAST(:p AS jsonb))"
                ),
                {"s": session, "q": seq, "r": recorded, "p": '{"lat": 0}'},
            )
    await api.runtime.purge_old_readings()  # default retention: 24 h
    async with engine.connect() as conn:
        left = (await conn.execute(text("SELECT seq FROM sensor_readings ORDER BY seq"))).scalars().all()
    assert left == [2, 3]


async def test_health_reports_database_status(api: Api) -> None:
    r = await api.client.get("/health")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


async def test_restart_restores_newest_reading_and_waits_before_judging(api: Api, engine: AsyncEngine) -> None:
    session = str(uuid4())
    for i in range(3):
        recorded = (api.clock.now() - timedelta(seconds=3 - i)).isoformat()
        await api.ingest(
            {
                "session_id": session,
                "readings": [{"sensor_id": "gps", "seq": i, "recorded_at": recorded, "payload": gps_payload(i)}],
            }
        )
    clock = ManualClock(api.clock.now() + timedelta(seconds=30))  # API was down for 30 s
    server, _ = await start_api(engine, clock)
    try:
        runtime = server.app.state.runtime
        gps = next(a for a in runtime.detector.assess_all(clock.now()) if a.sensor_id == "gps")
        assert gps.latest is not None and gps.latest.seq == 2  # restored from the database
        assert gps.state.value == "unknown"  # not "silent" during the startup grace
        assert gps.age_s is not None and gps.age_s > 30  # and its age is honest
        clock.advance(6)
        gps = next(a for a in runtime.detector.assess_all(clock.now()) if a.sensor_id == "gps")
        assert gps.state.value == "silent"
    finally:
        await server.__aexit__()
