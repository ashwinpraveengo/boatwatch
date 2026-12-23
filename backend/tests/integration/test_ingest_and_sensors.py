"""Ingestion, persistence, latest-reading selection and history."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.session import make_session_factory
from app.seed import seed
from app.services.readings import latest_per_sensor
from tests.helpers import battery_payload, gps_payload
from tests.integration.conftest import Api, make_settings


def reading(api: Api, sensor: str, seq: int, ago_s: float, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "sensor_id": sensor,
        "seq": seq,
        "recorded_at": (api.clock.now() - timedelta(seconds=ago_s)).isoformat(),
        "payload": payload,
    }


async def test_schema_and_demo_data(api: Api, engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        sensors = (await conn.execute(text("SELECT id, expected_hz FROM sensors ORDER BY id"))).all()
        users = (await conn.execute(text("SELECT username, role, password_hash FROM users ORDER BY id"))).all()
    assert [(s.id, s.expected_hz) for s in sensors] == [("battery", 1.0), ("gps", 1.0), ("motion", 20.0)]
    assert [(u.username, u.role) for u in users] == [("viewer", "viewer"), ("operator", "operator")]
    assert all(u.password_hash.startswith("$argon2id$") for u in users)
    # Seeding again (every container start) changes nothing.
    await seed(make_session_factory(engine), make_settings())
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one() == 2


async def test_ingest_stores_both_timestamps_and_ignores_duplicates(api: Api, engine: AsyncEngine) -> None:
    session = str(uuid4())
    body = {
        "session_id": session,
        "readings": [reading(api, "gps", i, 3 - i, gps_payload(i)) for i in range(3)],
    }
    first = await api.ingest(body)
    assert first.status_code == 200, first.text
    assert first.json() | {"received_at": None} == {
        "received_at": None,
        "accepted": 3,
        "duplicates": 0,
        "rejected": [],
    }
    # The same batch again: a replay after a lost acknowledgement.
    replay = await api.ingest(body)
    assert replay.json()["accepted"] == 0 and replay.json()["duplicates"] == 3

    async with engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT seq, recorded_at, received_at FROM sensor_readings ORDER BY seq"))
        ).all()
    assert len(rows) == 3
    assert all(r.received_at == api.clock.now() for r in rows)
    assert [round((r.received_at - r.recorded_at).total_seconds()) for r in rows] == [3, 2, 1]

    sensors = (await api.client.get("/sensors", headers=await api.headers("viewer"))).json()
    gps = next(s for s in sensors["sensors"] if s["id"] == "gps")
    assert gps["counters"]["duplicates"] == 3


async def test_bad_readings_are_rejected_individually_with_reasons(api: Api) -> None:
    good = reading(api, "battery", 1, 0.1, battery_payload(80.0, 9.0))
    body = {
        "session_id": str(uuid4()),
        "readings": [
            good,
            reading(api, "radar", 1, 0.1, {}),
            reading(api, "battery", 2, -30, battery_payload(80.0, 9.0)),  # 30 s in the future
            reading(api, "battery", 3, 0.1, {**battery_payload(80.0, 9.0), "soc_pct": 140}),
            reading(api, "battery", 4, 0.1, {**battery_payload(80.0, 9.0), "voltage_v": "high"}),
        ],
    }
    r = await api.ingest(body)
    assert r.status_code == 200
    result = r.json()
    assert result["accepted"] == 1
    reasons = {x["index"]: x["reason"] for x in result["rejected"]}
    assert "unknown sensor 'radar'" in reasons[1]
    assert "in the future" in reasons[2]
    assert "soc_pct=140" in reasons[3]
    assert "voltage_v must be a number" in reasons[4]


async def test_malformed_requests_get_clear_422s(api: Api) -> None:
    r = await api.client.post(
        "/internal/ingest",
        content=b"{not json",
        headers={"X-Ingest-Token": "test-ingest-token", "Content-Type": "application/json"},
    )
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert "not valid JSON" in r.json()["detail"]

    naive = {"session_id": str(uuid4()), "readings": [{"sensor_id": "gps", "seq": 0,
             "recorded_at": "2026-12-23T10:00:00", "payload": {}}]}  # fmt: skip
    r = await api.ingest(naive)
    assert r.status_code == 422 and "timezone" in r.json()["detail"]

    r = await api.ingest({"session_id": str(uuid4()), "readings": []})
    assert r.status_code == 422

    r = await api.ingest({"session_id": "x", "readings": []}, token="wrong")
    assert r.status_code == 401 and r.json()["code"] == "invalid_ingest_token"


async def test_old_reading_never_replaces_newer_live_value(api: Api, engine: AsyncEngine) -> None:
    session = str(uuid4())
    await api.ingest({"session_id": session, "readings": [reading(api, "gps", 10, 0.2, gps_payload(10))]})
    # A backlog reading recorded 30 s earlier arrives afterwards.
    await api.ingest({"session_id": session, "readings": [reading(api, "gps", 5, 30, gps_payload(5))]})

    sensors = (await api.client.get("/sensors", headers=await api.headers("viewer"))).json()["sensors"]
    gps = next(s for s in sensors if s["id"] == "gps")
    assert gps["latest"]["seq"] == 10
    assert gps["age_s"] < 1
    assert gps["state"] == "delayed"
    assert gps["counters"]["out_of_order"] == 1
    assert gps["trusted"] is False

    # The database agrees: latest by recorded_at, not by arrival.
    async with make_session_factory(engine)() as session_db:
        assert (await latest_per_sensor(session_db))["gps"].seq == 10


async def test_simulator_restart_resets_seq_without_collisions(api: Api, engine: AsyncEngine) -> None:
    for _ in range(2):  # two "boots", both starting at seq 0
        r = await api.ingest({"session_id": str(uuid4()), "readings": [reading(api, "gps", 0, 0.1, gps_payload(0))]})
        assert r.json()["accepted"] == 1
    async with engine.connect() as conn:
        assert (await conn.execute(text("SELECT count(*) FROM sensor_readings"))).scalar_one() == 2


async def test_history_is_bucketed_by_recorded_time_with_gaps_and_late_marks(api: Api) -> None:
    session = str(uuid4())
    now = api.clock.now()
    # Live fixes for t-60..t-41 and t-20..t-1, each received 50 ms after it was
    # recorded; nothing for t-40..t-21 (a link drop).
    for i in [*range(0, 20), *range(40, 60)]:
        api.clock.set(now - timedelta(seconds=60 - i - 0.05))
        await api.ingest({"session_id": session, "readings": [reading(api, "gps", i, 0.05, gps_payload(i))]})
    api.clock.set(now)
    # Then five readings from inside the gap are backfilled, arriving now (late).
    backfill = [reading(api, "gps", i, 60 - i, gps_payload(i)) for i in range(25, 30)]
    await api.ingest({"session_id": session, "readings": backfill})

    r = await api.client.get("/sensors/gps/history?seconds=70&points=70", headers=await api.headers("viewer"))
    assert r.status_code == 200
    h = r.json()
    assert h["bucket_s"] == 1.0
    assert [f["name"] for f in h["fields"]] == ["sog_kn"]
    points = h["points"]
    assert len(points) == 45  # 20 + 5 + 20 buckets; the rest of the gap has no points at all
    assert sum(p["late"] for p in points) == 5
    times = [p["t"] for p in points]
    assert times == sorted(times)

    r = await api.client.get("/sensors/radar/history", headers=await api.headers("viewer"))
    assert r.status_code == 404 and "Unknown sensor" in r.json()["detail"]
    r = await api.client.get("/sensors/gps/history?seconds=99999", headers=await api.headers("viewer"))
    assert r.status_code == 422
