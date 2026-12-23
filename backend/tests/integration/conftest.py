"""Integration fixtures: a real PostgreSQL test database and a real HTTP server.

The API runs under uvicorn inside the test's event loop, so HTTP and
WebSocket traffic goes through a real socket. Time is a ManualClock and the
watchdog loop is disabled: tests call runtime.tick() explicitly, which makes
alert timing deterministic without sleeping.

Safety: tests refuse to run against a database whose name does not end in
"_test", so they can never touch the demo database.
"""

import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.clock import ManualClock
from app.config import Settings
from app.db.session import make_session_factory
from app.main import create_app
from app.runtime import Runtime
from app.seed import seed

BACKEND_DIR = Path(__file__).resolve().parents[2]
DATABASE_URL = os.environ.get(
    "BOATWATCH_TEST_DATABASE_URL", "postgresql+asyncpg://boatwatch:devpass@127.0.0.1:55432/boatwatch_test"
)
if not (make_url(DATABASE_URL).database or "").endswith("_test"):
    raise RuntimeError(f"refusing to run integration tests against non-test database {DATABASE_URL!r}")

PASSWORDS = {"viewer": "viewer-test-pw", "operator": "operator-test-pw"}


def _alembic(*args: str) -> None:
    env = {**os.environ, "BOATWATCH_DATABASE_URL": DATABASE_URL}
    subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND_DIR, env=env, check=True, capture_output=True)  # noqa: S603


@pytest.fixture(scope="session")
def migrated_db() -> str:
    """Fresh schema for the run: proves the migration applies from scratch."""
    _alembic("downgrade", "base")
    _alembic("upgrade", "head")
    return DATABASE_URL


@pytest.fixture(scope="session")
async def engine(migrated_db: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(migrated_db)
    yield eng
    await eng.dispose()


async def reset_database(engine: AsyncEngine) -> None:
    # session_replication_role=replica skips user triggers, including the
    # append-only guard on audit_events; only the test superuser can do this.
    async with engine.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text("TRUNCATE audit_events, alerts, sensor_readings, users, sensors, app_settings RESTART IDENTITY")
        )


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": DATABASE_URL,
        "jwt_secret": SecretStr("integration-test-secret-0123456789abcdef"),
        "demo_viewer_password": SecretStr(PASSWORDS["viewer"]),
        "demo_operator_password": SecretStr(PASSWORDS["operator"]),
        "ingest_token": SecretStr("test-ingest-token"),
        "simulator_control_token": SecretStr("test-control-token"),
        "simulator_url": "http://127.0.0.1:9",  # replaced when a fake simulator is used
        "watchdog_interval_s": 0,
        "simulator_poll_interval_s": 0,
        "retention_interval_s": 0,
        "broadcast_interval_s": 0.05,
        "startup_grace_s": 5.0,
        "ws_auth_timeout_s": 0.5,
        "static_dir": "/nonexistent",
    }
    values.update(overrides)
    return Settings(**values)


class LiveServer:
    """uvicorn running in the current event loop on a free port."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
        self._task: asyncio.Task[None] | None = None
        self.port = 0

    async def __aenter__(self) -> "LiveServer":
        self._task = asyncio.create_task(self.server.serve())
        for _ in range(500):
            if self.server.started:
                break
            if self._task.done():
                self._task.result()
            await asyncio.sleep(0.01)
        else:
            raise RuntimeError("server did not start")
        self.port = self.server.servers[0].sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.server.should_exit = True
        if self._task:
            await self._task

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@dataclass
class Api:
    """Handle on a running API for tests."""

    server: LiveServer
    client: httpx.AsyncClient
    clock: ManualClock
    settings: Settings

    @property
    def runtime(self) -> Runtime:
        runtime: Runtime = self.server.app.state.runtime
        return runtime

    @property
    def ws_url(self) -> str:
        return self.server.url.replace("http://", "ws://") + "/live"

    async def token(self, role: str) -> str:
        r = await self.client.post("/auth/login", json={"username": role, "password": PASSWORDS[role]})
        assert r.status_code == 200, r.text
        return str(r.json()["access_token"])

    async def headers(self, role: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self.token(role)}"}

    async def ingest(self, body: dict[str, Any], token: str = "test-ingest-token") -> httpx.Response:
        return await self.client.post("/internal/ingest", json=body, headers={"X-Ingest-Token": token})


async def start_api(engine: AsyncEngine, clock: ManualClock, **overrides: Any) -> tuple[LiveServer, Settings]:
    settings = make_settings(**overrides)
    server = LiveServer(create_app(settings, clock))
    await server.__aenter__()
    return server, settings


@pytest.fixture
async def api(engine: AsyncEngine) -> AsyncIterator[Api]:
    await reset_database(engine)
    await seed(make_session_factory(engine), make_settings())
    clock = ManualClock(datetime.now(UTC).replace(microsecond=0))
    server, settings = await start_api(engine, clock)
    async with httpx.AsyncClient(base_url=server.url, timeout=10) as client:
        yield Api(server, client, clock, settings)
    await server.__aexit__()


class FakeSimulator:
    """Stands in for the simulator's control API."""

    def __init__(self) -> None:
        self.commands: list[dict[str, Any]] = []
        app = FastAPI()

        @app.post("/faults")
        async def faults(request: Request) -> JSONResponse:
            if request.headers.get("x-control-token") != "test-control-token":
                return JSONResponse({"detail": "bad token"}, status_code=401)
            body = await request.json()
            self.commands.append(body)
            return JSONResponse({"ok": True, "changed": True, "message": f"Started: {body}", "status": {}})

        @app.get("/status")
        async def status() -> dict[str, Any]:
            return {"faults": {"silent": {}, "frozen": {}, "link_drop": None}}

        self.server = LiveServer(app)


@pytest.fixture
async def fake_simulator() -> AsyncIterator[FakeSimulator]:
    sim = FakeSimulator()
    async with sim.server:
        yield sim
