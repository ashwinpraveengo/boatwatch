"""WS /live: authentication, snapshots, reconnection and bounded queues."""

import asyncio
import json
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.services.live import LiveClient
from tests.integration.conftest import Api


async def next_message(ws: ClientConnection, type_: str) -> dict[str, Any]:
    while True:
        message = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if message["type"] == type_:
            return dict(message)


async def close_code(ws: ClientConnection) -> int | None:
    with pytest.raises(ConnectionClosed) as info:
        await asyncio.wait_for(ws.recv(), timeout=5)
    return info.value.rcvd.code if info.value.rcvd else None


async def test_requires_auth_message(api: Api) -> None:
    async with connect(api.ws_url) as ws:  # sends nothing
        assert await close_code(ws) == 4401
    async with connect(api.ws_url) as ws:
        await ws.send(json.dumps({"type": "auth", "token": "forged"}))
        assert await close_code(ws) == 4401
    async with connect(api.ws_url) as ws:
        await ws.send("not json")
        assert await close_code(ws) == 4401


async def test_snapshot_then_stream_and_clean_disconnect(api: Api) -> None:
    token = await api.token("viewer")
    async with connect(api.ws_url) as ws:
        await ws.send(json.dumps({"type": "auth", "token": token}))
        hello = await next_message(ws, "hello")
        assert hello["user"] == {"username": "viewer", "role": "viewer"}
        state = await next_message(ws, "state")
        assert [s["id"] for s in state["sensors"]] == ["gps", "battery", "motion"]
        assert {"version", "open", "unacknowledged"} <= state["alerts"].keys()
        second = await next_message(ws, "state")
        assert second["seq"] > state["seq"]
        assert api.runtime.hub.count == 1
    for _ in range(100):
        if api.runtime.hub.count == 0:
            break
        await asyncio.sleep(0.01)
    assert api.runtime.hub.count == 0


async def test_reconnect_gets_a_full_snapshot_including_changes_missed_while_away(api: Api) -> None:
    token = await api.token("operator")
    async with connect(api.ws_url) as ws:
        await ws.send(json.dumps({"type": "auth", "token": token}))
        before = await next_message(ws, "state")
    assert before["alerts"]["open"] == []

    # While disconnected, the motion sensor goes silent and an alert opens.
    api.clock.advance(10)
    await api.runtime.tick()

    async with connect(api.ws_url) as ws:
        await ws.send(json.dumps({"type": "auth", "token": token}))
        after = await next_message(ws, "state")
    assert after["alerts"]["version"] > before["alerts"]["version"]
    assert {a["sensor_id"] for a in after["alerts"]["open"]} == {"gps", "battery", "motion"}


async def test_multiple_clients_receive_updates(api: Api) -> None:
    token = await api.token("viewer")
    sockets = [await connect(api.ws_url) for _ in range(3)]
    try:
        for ws in sockets:
            await ws.send(json.dumps({"type": "auth", "token": token}))
        states = [await next_message(ws, "state") for ws in sockets]
        assert all(s["clients"] >= 1 for s in states)
        assert api.runtime.hub.count == 3
    finally:
        for ws in sockets:
            await ws.close()


async def test_token_expiry_closes_the_stream(api: Api) -> None:
    token = await api.token("viewer")
    async with connect(api.ws_url) as ws:
        await ws.send(json.dumps({"type": "auth", "token": token}))
        await next_message(ws, "state")
        api.clock.advance(api.settings.token_ttl_s + 1)
        assert await close_code(ws) == 4401


async def test_slow_client_queue_stays_bounded() -> None:
    client = LiveClient(websocket=None, user_id=1, username="u", role="viewer", expires_at=None,  # type: ignore[arg-type]
                        queue=asyncio.Queue(maxsize=4))  # fmt: skip
    for i in range(1000):
        client.offer(str(i))
    assert client.queue.qsize() == 4
    assert client.dropped == 996
    assert [client.queue.get_nowait() for _ in range(4)] == ["996", "997", "998", "999"]  # newest kept
