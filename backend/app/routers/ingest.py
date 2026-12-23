"""Telemetry intake used by the simulator (or a real boat gateway)."""

import secrets

from fastapi import APIRouter, Depends, Header

from app.deps import get_runtime
from app.errors import ApiError
from app.runtime import Runtime
from app.schemas import IngestBatch, IngestResult
from app.services.ingest import ingest_batch

router = APIRouter(tags=["ingest"])


def require_ingest_token(
    x_ingest_token: str | None = Header(default=None), runtime: Runtime = Depends(get_runtime)
) -> None:
    expected = runtime.settings.ingest_token.get_secret_value()
    # Constant-time comparison so the token cannot be guessed byte by byte.
    if x_ingest_token is None or not secrets.compare_digest(x_ingest_token, expected):
        raise ApiError(401, "invalid_ingest_token", "Missing or wrong X-Ingest-Token header.")


@router.post("/internal/ingest", response_model=IngestResult, dependencies=[Depends(require_ingest_token)])
async def ingest(batch: IngestBatch, runtime: Runtime = Depends(get_runtime)) -> IngestResult:
    """Store a batch of readings. received_at is stamped here, by the server clock.

    Well-formed readings are stored even if others in the batch are rejected;
    each rejection is listed with its index and reason. Duplicates (same sensor,
    session and seq) are counted and ignored.
    """
    received_at = runtime.clock.now()
    if len(batch.readings) > runtime.settings.max_batch_readings:
        raise ApiError(413, "batch_too_large", f"At most {runtime.settings.max_batch_readings} readings per request.")
    return await ingest_batch(runtime.session_factory, runtime.detector, runtime.settings, batch, received_at)
