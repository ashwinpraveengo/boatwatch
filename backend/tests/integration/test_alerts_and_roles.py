"""Alert lifecycle, roles, audit and fault commands through the real API."""

import asyncio
import random
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import ManualClock
from app.sensors import MOTION
from tests.helpers import motion_payload
from tests.integration.conftest import Api, FakeSimulator, start_api

SESSION = str(uuid4())


async def send_motion(api: Api, start_seq: int, count: int, payload: dict[str, Any] | None = None) -> int:
    """Send `count` motion samples at 20 Hz the way the simulator does: two
    samples per 100 ms batch, with the clock advancing between batches, so
    transport delay stays realistic (~50 ms)."""
    rng = random.Random(start_seq)
    for first in range(start_seq, start_seq + count, 2):
        seqs = range(first, min(first + 2, start_seq + count))
        api.clock.advance(0.05 * len(seqs))
        now = api.clock.now()
        readings = [
            {
                "sensor_id": "motion",
                "seq": seq,
                "recorded_at": (now - timedelta(seconds=0.05 * (seqs[-1] - seq) + 0.02)).isoformat(),
                "payload": payload or motion_payload(rng),
            }
            for seq in seqs
        ]
        r = await api.ingest({"session_id": SESSION, "readings": readings})
        assert r.status_code == 200, r.text
        assert r.json()["accepted"] == len(seqs), r.text
    return start_seq + count


async def alerts(api: Api, role: str = "viewer", sensor: str | None = "motion") -> dict[str, Any]:
    """GET /alerts, by default narrowed to the motion sensor these tests exercise.

    (GPS and battery send nothing in these tests, so after the startup grace
    they are - correctly - silent too.)
    """
    r = await api.client.get("/alerts", headers=await api.headers(role))
    assert r.status_code == 200
    data = dict(r.json())
    if sensor:
        data["open"] = [a for a in data["open"] if a["sensor_id"] == sensor]
        data["past"] = [a for a in data["past"] if a["sensor_id"] == sensor]
    return data


async def make_silent_alert(api: Api) -> int:
    api.clock.advance(6)  # past the startup grace
    await send_motion(api, 0, 10)
    await api.runtime.tick()
    assert (await alerts(api))["open"] == []
    api.clock.advance(MOTION.silent_after_s + 0.1)  # past the motion silence limit
    await api.runtime.tick()
    data = await alerts(api)
    assert [a["fault_type"] for a in data["open"]] == ["silent"]
    return int(data["open"][0]["id"])


class TestLifecycle:
    async def test_silence_opens_one_alert_that_recovers_and_recurs_as_new_incident(self, api: Api) -> None:
        alert_id = await make_silent_alert(api)
        first = (await alerts(api))["open"][0]
        assert first["fault_type"] == "silent" and first["sensor_id"] == "motion"
        assert first["fault_active"] and not first["acknowledged"]
        assert "No new Motion reading received" in first["message"]

        for _ in range(20):  # the fault continues: still exactly one alert
            api.clock.advance(0.5)
            await api.runtime.tick()
        assert [a["id"] for a in (await alerts(api))["open"]] == [alert_id]

        # Readings resume. The alert resolves only once the fault has stayed
        # clear for the 1 s recovery hold, and records when recovery began.
        seq = await send_motion(api, 10, 2)
        await api.runtime.tick()
        recovered_at = api.clock.now()
        seq = await send_motion(api, seq, 16)  # +0.8 s
        await api.runtime.tick()
        assert len((await alerts(api))["open"]) == 1
        await send_motion(api, seq, 4)  # +1.0 s
        await api.runtime.tick()
        data = await alerts(api)
        assert data["open"] == []
        assert data["past"][0]["id"] == alert_id
        assert datetime.fromisoformat(data["past"][0]["resolved_at"]) == recovered_at

        # The same fault again is a new incident.
        api.clock.advance(MOTION.silent_after_s + 0.1)
        await api.runtime.tick()
        assert (await alerts(api))["open"][0]["id"] != alert_id

    async def test_frozen_motion_is_detected_from_data_alone(self, api: Api) -> None:
        api.clock.advance(6)
        seq = await send_motion(api, 0, 10)
        frozen = motion_payload(random.Random(99))
        await send_motion(api, seq, 25, frozen)
        await api.runtime.tick()
        data = await alerts(api)
        assert [(a["sensor_id"], a["fault_type"]) for a in data["open"]] == [("motion", "frozen")]
        sensors = (await api.client.get("/sensors", headers=await api.headers("viewer"))).json()["sensors"]
        motion = next(s for s in sensors if s["id"] == "motion")
        assert motion["state"] == "frozen" and motion["trusted"] is False
        assert motion["age_s"] < 0.1  # fresh timestamps, still not trusted

    async def test_alerts_survive_an_api_restart(self, api: Api, engine: AsyncEngine) -> None:
        await make_silent_alert(api)
        before = {a["id"] for a in (await alerts(api, sensor=None))["open"]}
        # A second API process on the same database plays the restarted API.
        clock = ManualClock(api.clock.now())
        server, _ = await start_api(engine, clock)
        try:
            runtime = server.app.state.runtime
            assert {a.id for a in runtime.alerts.open_alerts()} == before
            await runtime.tick()  # inside the startup grace: nothing new, nothing resolved
            clock.advance(6)  # past the grace; every sensor is still silent
            await runtime.tick()
            async with httpx.AsyncClient(base_url=server.url) as client:
                login = await client.post("/auth/login", json={"username": "viewer", "password": "viewer-test-pw"})
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                data = (await client.get("/alerts", headers=headers)).json()
            assert {a["id"] for a in data["open"]} == before  # adopted, not duplicated
        finally:
            await server.__aexit__()


class TestRoles:
    async def test_unauthenticated_requests_are_refused(self, api: Api) -> None:
        for method, path in [("GET", "/sensors"), ("GET", "/alerts"), ("POST", "/alerts/1/acknowledge"),
                             ("POST", "/simulator/faults"), ("GET", "/audit")]:  # fmt: skip
            r = await api.client.request(method, path)
            assert r.status_code == 401, path
            assert r.headers["www-authenticate"] == "Bearer"
        r = await api.client.get("/sensors", headers={"Authorization": "Bearer not-a-token"})
        assert r.status_code == 401 and r.json()["code"] == "invalid_token"

    async def test_login_failures_do_not_reveal_which_part_was_wrong(self, api: Api) -> None:
        a = await api.client.post("/auth/login", json={"username": "operator", "password": "nope"})
        b = await api.client.post("/auth/login", json={"username": "nobody", "password": "nope"})
        assert a.status_code == b.status_code == 401
        assert a.json() == b.json() == {"detail": "Invalid username or password.", "code": "invalid_credentials"}
        c = await api.client.post("/auth/login", json={"username": "", "password": ""})
        assert c.status_code == 422

    async def test_viewer_calling_acknowledge_directly_gets_403_and_is_audited(self, api: Api) -> None:
        alert_id = await make_silent_alert(api)
        r = await api.client.post(f"/alerts/{alert_id}/acknowledge", headers=await api.headers("viewer"))
        assert r.status_code == 403
        body = r.json()
        assert body["code"] == "forbidden" and body["your_role"] == "viewer"
        assert "Operators only" in body["detail"]
        assert (await alerts(api))["open"][0]["acknowledged"] is False

        audit = (await api.client.get("/audit", headers=await api.headers("operator"))).json()["events"]
        assert audit[0]["username"] == "viewer" and audit[0]["outcome"] == "denied"
        assert audit[0]["target"] == f"alert:{alert_id}"
        # Viewers cannot read the audit log either.
        assert (await api.client.get("/audit", headers=await api.headers("viewer"))).status_code == 403

    async def test_operator_acknowledges_once_and_fault_stays_active(self, api: Api) -> None:
        alert_id = await make_silent_alert(api)
        headers = await api.headers("operator")
        r = await api.client.post(f"/alerts/{alert_id}/acknowledge", headers=headers)
        assert r.status_code == 200, r.text
        ack = r.json()
        assert ack["alert"]["acknowledged_by"] == "operator"
        assert ack["alert"]["fault_active"] is True  # acknowledged is not fixed
        assert "still active" in ack["message"]

        again = await api.client.post(f"/alerts/{alert_id}/acknowledge", headers=headers)
        assert again.status_code == 409 and "already acknowledged by operator" in again.json()["detail"]
        missing = await api.client.post("/alerts/999999/acknowledge", headers=headers)
        assert missing.status_code == 404
        bad = await api.client.post("/alerts/abc/acknowledge", headers=headers)
        assert bad.status_code == 422

        events = (await api.client.get("/audit", headers=headers)).json()["events"]
        successes = [e for e in events if e["action"] == "alert.acknowledge" and e["outcome"] == "success"]
        assert len(successes) == 1 and successes[0]["details"]["fault_active"] is True

    async def test_concurrent_acknowledgements_have_exactly_one_winner(self, api: Api, engine: AsyncEngine) -> None:
        alert_id = await make_silent_alert(api)
        headers = await api.headers("operator")
        results = await asyncio.gather(
            *(api.client.post(f"/alerts/{alert_id}/acknowledge", headers=headers) for _ in range(10))
        )
        assert sorted(r.status_code for r in results) == [200] + [409] * 9
        async with engine.connect() as conn:
            count = await conn.execute(
                text("SELECT count(*) FROM audit_events WHERE action='alert.acknowledge' AND outcome='success'")
            )
            assert count.scalar_one() == 1

    async def test_audit_log_is_append_only(self, api: Api, engine: AsyncEngine) -> None:
        alert_id = await make_silent_alert(api)
        await api.client.post(f"/alerts/{alert_id}/acknowledge", headers=await api.headers("operator"))
        for statement in ("UPDATE audit_events SET username = 'someone-else'", "DELETE FROM audit_events"):
            with pytest.raises(DBAPIError, match="append-only"):
                async with engine.begin() as conn:
                    await conn.execute(text(statement))


class TestSimulatorControls:
    async def test_fault_commands_need_operator_and_valid_input(
        self, api: Api, engine: AsyncEngine, fake_simulator: FakeSimulator
    ) -> None:
        server, _ = await start_api(engine, api.clock, simulator_url=fake_simulator.server.url)
        try:
            async with httpx.AsyncClient(base_url=server.url) as client:
                tokens = {}
                for role, pw in (("viewer", "viewer-test-pw"), ("operator", "operator-test-pw")):
                    login = await client.post("/auth/login", json={"username": role, "password": pw})
                    tokens[role] = {"Authorization": f"Bearer {login.json()['access_token']}"}
                cmd = {"action": "start", "fault": "frozen", "sensor": "gps"}

                r = await client.post("/simulator/faults", json=cmd, headers=tokens["viewer"])
                assert r.status_code == 403
                assert fake_simulator.commands == []

                r = await client.post("/simulator/faults", json={"action": "start", "fault": "silent"},
                                      headers=tokens["operator"])  # fmt: skip
                assert r.status_code == 422 and "needs a 'sensor'" in r.json()["detail"]
                r = await client.post("/simulator/faults", json={**cmd, "sensor": "radar"}, headers=tokens["operator"])
                assert r.status_code == 422 and r.json()["errors"][0]["field"] == "sensor"

                r = await client.post("/simulator/faults", json=cmd, headers=tokens["operator"])
                assert r.status_code == 200 and r.json()["ok"] is True
                assert fake_simulator.commands == [cmd]

                audit = (await client.get("/audit", headers=tokens["operator"])).json()["events"]
                assert [(e["action"], e["outcome"]) for e in audit[:2]] == [
                    ("simulator.fault", "success"),
                    ("simulator.fault", "denied"),
                ]
        finally:
            await server.__aexit__()

    async def test_unreachable_simulator_is_a_clear_503(self, api: Api) -> None:
        r = await api.client.post("/simulator/faults", json={"action": "reset"}, headers=await api.headers("operator"))
        assert r.status_code == 503 and r.json()["code"] == "simulator_unavailable"
