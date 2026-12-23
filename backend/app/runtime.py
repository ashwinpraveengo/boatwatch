"""Long-lived application state and background loops.

    ingest request ──> detector (in memory) <── watchdog loop (every 100 ms)
                                                   │ assess every sensor
                                                   └─> alert manager ──> PostgreSQL
    broadcast loop (every 250 ms) ──> state snapshot ──> every WebSocket client

The watchdog is what makes silence detectable: it runs on a timer, so a
sensor that sends nothing is still evaluated.

The API runs as a single process on purpose: detector state lives in memory.
Scaling past one boat is discussed in docs/SCALING.md.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.tokens import TokenError, TokenService
from app.clock import Clock
from app.config import Settings
from app.db.models import User
from app.detection.engine import Detector
from app.detection.types import Assessment
from app.schemas import LiveAlerts, SensorOut, StateMessage, VesselOut
from app.sensors import SENSORS
from app.services import readings
from app.services.alerts import AlertManager
from app.services.audit import Actor
from app.services.live import LiveHub
from app.services.simulator_client import SimulatorClient, SimulatorRejected, SimulatorUnavailable
from app.services.views import alert_view, sensor_view

log = logging.getLogger("boatwatch.runtime")


class Runtime:
    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        tokens: TokenService,
        simulator: SimulatorClient,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.clock = clock
        self.tokens = tokens
        self.simulator = simulator
        self.detector = Detector(SENSORS, clock.now(), settings.startup_grace_s)
        self.alerts = AlertManager(session_factory)
        self.hub = LiveHub(settings.ws_max_clients)
        self.vessel = VesselOut(id=settings.vessel_id, name=settings.vessel_name)
        self.simulator_status: dict[str, Any] | None = None
        self._state_seq = 0
        self._tasks: list[asyncio.Task[None]] = []

    # -- lifecycle ---------------------------------------------------------------

    async def start(self) -> None:
        async with self.session_factory() as session:
            latest = await readings.latest_per_sensor(session)
        for sensor_id, obs in latest.items():
            if sensor_id in self.detector.monitors:
                self.detector.monitors[sensor_id].restore(obs)
        await self.alerts.load_open()
        s = self.settings
        loops: list[tuple[str, float, Callable[[], Awaitable[object]]]] = [
            ("watchdog", s.watchdog_interval_s, self.tick),
            ("broadcast", s.broadcast_interval_s, self.broadcast),
            ("simulator-status", s.simulator_poll_interval_s, self.refresh_simulator_status),
            ("retention", s.retention_interval_s, self.purge_old_readings),
        ]
        for name, interval, fn in loops:
            if interval > 0:
                self._tasks.append(asyncio.create_task(self._every(name, interval, fn), name=name))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for client in self.hub.clients():
            # The socket may already be gone; closing is best effort.
            with contextlib.suppress(Exception):
                await client.websocket.close(code=1001, reason="server shutting down")
        await self.simulator.close()

    async def _every(self, name: str, interval: float, fn: Callable[[], Awaitable[object]]) -> None:
        loop = asyncio.get_running_loop()
        next_run = loop.time()
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("%s loop iteration failed", name)
            # Schedule against a fixed timeline so the period does not drift.
            next_run += interval
            delay = next_run - loop.time()
            if delay < 0:
                next_run = loop.time()
                delay = 0
            await asyncio.sleep(delay)

    # -- periodic work -----------------------------------------------------------

    async def tick(self) -> list[Assessment]:
        """Watchdog: evaluate every sensor now, open/resolve alerts accordingly."""
        now = self.clock.now()
        assessments = self.detector.assess_all(now)
        await self.alerts.sync(assessments, now)
        return assessments

    def sensor_views(self) -> list[SensorOut]:
        return [sensor_view(a) for a in self.detector.assess_all(self.clock.now())]

    def state_message(self) -> str:
        self._state_seq += 1
        open_alerts = self.alerts.open_alerts()
        message = StateMessage(
            seq=self._state_seq,
            server_time=self.clock.now(),
            vessel=self.vessel,
            sensors=self.sensor_views(),
            alerts=LiveAlerts(
                version=self.alerts.version,
                open=[alert_view(a) for a in open_alerts],
                unacknowledged=sum(1 for a in open_alerts if a.acknowledged_at is None),
            ),
            simulator=self.simulator_status,
            clients=self.hub.count,
        )
        return message.model_dump_json()

    async def broadcast(self) -> None:
        if self.hub.count:
            self.hub.broadcast(self.state_message())

    async def refresh_simulator_status(self) -> None:
        try:
            status = await self.simulator.status()
            self.simulator_status = {"reachable": True, **status}
        except (SimulatorUnavailable, SimulatorRejected) as exc:
            self.simulator_status = {"reachable": False, "error": str(exc)}

    async def purge_old_readings(self) -> None:
        cutoff = self.clock.now() - timedelta(hours=self.settings.retention_hours)
        total = 0
        for sensor_id in SENSORS:
            while True:
                async with self.session_factory() as session, session.begin():
                    deleted = await readings.purge_older_than(session, sensor_id, cutoff)
                total += deleted
                if deleted == 0:
                    break
        if total:
            log.info("retention: deleted %d readings recorded before %s", total, cutoff.isoformat())

    # -- authentication ------------------------------------------------------------

    async def authenticate(self, token: str) -> tuple[Actor, datetime] | None:
        """Verify a token and load the user's *current* role from the database."""
        try:
            claims = self.tokens.verify(token, self.clock.now())
        except TokenError:
            return None
        async with self.session_factory() as session:
            user = (
                await session.execute(select(User).where(User.id == claims.user_id, User.is_active.is_(True)))
            ).scalar_one_or_none()
        if user is None:
            return None
        return Actor(
            id=user.id, username=user.username, display_name=user.display_name, role=user.role
        ), claims.expires_at
