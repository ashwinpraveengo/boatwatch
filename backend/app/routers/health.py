from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.deps import get_runtime
from app.runtime import Runtime

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(runtime: Runtime = Depends(get_runtime)) -> JSONResponse:
    """Unauthenticated liveness/readiness probe (used by the Docker healthcheck)."""
    body: dict[str, Any] = {"status": "ok", "time": runtime.clock.now().isoformat()}
    try:
        async with runtime.session_factory() as session:
            await session.execute(text("SELECT 1"))
        body["database"] = "ok"
    except Exception as exc:  # noqa: BLE001 - report, do not crash the probe
        body.update(status="degraded", database=f"unavailable: {type(exc).__name__}")
        return JSONResponse(body, status_code=503)
    return JSONResponse(body)
