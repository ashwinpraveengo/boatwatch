"""Internal control API of the simulator (not published outside Docker).

    POST /faults   {"action": "start"|"stop"|"reset", "fault": ..., "sensor": ...}
    GET  /status   current faults, uplink and counters
    GET  /health   liveness probe

Only the BoatWatch API calls this, with the shared X-Control-Token. Operators
reach it through POST /simulator/faults, which checks their role first.
"""

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from boatsim.config import SimConfig
from boatsim.engine import Simulator
from boatsim.faults import FaultError, utcnow


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start", "stop", "reset"]
    fault: Literal["silent", "frozen", "link_drop"] | None = None
    sensor: Literal["gps", "battery", "motion"] | None = None


def create_app(config: SimConfig | None = None, autostart: bool = True) -> FastAPI:
    config = config or SimConfig.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        sim = Simulator(config)
        app.state.sim = sim
        if autostart:
            sim.start()
        try:
            yield
        finally:
            await sim.stop()

    app = FastAPI(title="BoatWatch simulator", lifespan=lifespan)

    def require_token(x_control_token: str | None = Header(default=None)) -> None:
        if x_control_token is None or not secrets.compare_digest(x_control_token, config.control_token):
            raise HTTPException(401, "missing or wrong X-Control-Token")

    @app.post("/faults", dependencies=[Depends(require_token)])
    async def faults(body: FaultRequest, request: Request) -> dict[str, Any]:
        sim: Simulator = request.app.state.sim
        try:
            changed, message = sim.command(body.action, body.fault, body.sensor)
        except FaultError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "ok": True,
            "changed": changed,
            "message": message,
            "effective_at": utcnow().isoformat(),
            "status": sim.status(),
        }

    @app.get("/status", dependencies=[Depends(require_token)])
    async def status(request: Request) -> dict[str, Any]:
        sim: Simulator = request.app.state.sim
        return sim.status()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def build() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()
