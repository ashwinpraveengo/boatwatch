"""WS /live: the stream of updates.

Protocol
  1. Client connects and, within ws_auth_timeout_s, sends
        {"type": "auth", "token": "<access token from POST /auth/login>"}
     (The token is sent as a message, not in the URL, so it never lands in
     proxy or access logs.)
  2. Server replies {"type": "hello", ...} then streams {"type": "state", ...}
     snapshots every broadcast interval (250 ms by default).
  3. Close codes: 4401 = not authenticated / token expired (sign in again),
     1013 = server full (retry later), 1008 = protocol violation.
"""

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.runtime import Runtime
from app.services.live import LiveClient

router = APIRouter()
log = logging.getLogger("boatwatch.live")

CLOSE_AUTH = 4401
CLOSE_FULL = 1013
CLOSE_POLICY = 1008


async def _authenticate(ws: WebSocket, runtime: Runtime) -> LiveClient | None:
    try:
        raw = await asyncio.wait_for(ws.receive_text(), timeout=runtime.settings.ws_auth_timeout_s)
        message = json.loads(raw)
        token = message["token"] if message.get("type") == "auth" else None
    except TimeoutError:
        await ws.close(code=CLOSE_AUTH, reason="authentication timeout")
        return None
    except (ValueError, KeyError, TypeError, AttributeError):
        await ws.close(code=CLOSE_AUTH, reason="first message must be {type: auth, token}")
        return None
    result = await runtime.authenticate(token) if isinstance(token, str) else None
    if result is None:
        await ws.close(code=CLOSE_AUTH, reason="invalid or expired token")
        return None
    actor, expires_at = result
    return LiveClient(
        websocket=ws,
        user_id=actor.id,
        username=actor.username,
        role=actor.role,
        expires_at=expires_at,
        queue=asyncio.Queue(maxsize=runtime.settings.ws_queue_size),
    )


async def _send_loop(client: LiveClient, runtime: Runtime) -> None:
    while True:
        text = await client.queue.get()
        if runtime.clock.now() >= client.expires_at:
            await client.websocket.close(code=CLOSE_AUTH, reason="token expired")
            return
        try:
            await asyncio.wait_for(client.websocket.send_text(text), timeout=runtime.settings.ws_send_timeout_s)
        except TimeoutError:
            log.warning("closing slow WebSocket client %s", client.username)
            await client.websocket.close(code=CLOSE_POLICY, reason="client too slow")
            return


async def _receive_loop(ws: WebSocket) -> None:
    # Clients have nothing to send after auth; reading still matters because
    # it is how a disconnect is noticed promptly.
    while True:
        await ws.receive_text()


@router.websocket("/live")
async def live(ws: WebSocket) -> None:
    runtime: Runtime = ws.app.state.runtime
    await ws.accept()
    client = await _authenticate(ws, runtime)
    if client is None:
        return
    if not runtime.hub.register(client):
        await ws.close(code=CLOSE_FULL, reason="too many live clients")
        return
    tasks: list[asyncio.Task[None]] = []
    try:
        await ws.send_text(
            json.dumps(
                {
                    "type": "hello",
                    "user": {"username": client.username, "role": client.role},
                    "broadcast_interval_s": runtime.settings.broadcast_interval_s,
                    "token_expires_at": client.expires_at.isoformat(),
                }
            )
        )
        client.offer(runtime.state_message())  # initial snapshot, no waiting
        tasks = [asyncio.create_task(_send_loop(client, runtime)), asyncio.create_task(_receive_loop(ws))]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect | RuntimeError):
                log.warning("live connection for %s ended with %r", client.username, exc)
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        runtime.hub.unregister(client)
