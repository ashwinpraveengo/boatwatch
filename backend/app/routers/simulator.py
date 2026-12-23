"""Fault injection controls. These drive the *simulator*, not a vessel."""

from typing import Any

from fastapi import APIRouter, Depends, Request

from app.deps import client_ip, current_user, get_runtime, require_operator
from app.errors import ApiError
from app.runtime import Runtime
from app.schemas import FaultCommand
from app.services import audit
from app.services.audit import Actor
from app.services.simulator_client import SimulatorRejected, SimulatorUnavailable

router = APIRouter(prefix="/simulator", tags=["simulator"])


@router.post("/faults")
async def command_fault(
    request: Request,
    command: FaultCommand,
    user: Actor = Depends(require_operator("simulator.fault", "control simulated faults")),
    runtime: Runtime = Depends(get_runtime),
) -> dict[str, Any]:
    """Start or stop a simulated fault, or reset all faults. Operators only."""
    payload = command.model_dump(exclude_none=True)
    outcome, detail, result = "success", None, None
    try:
        result = await runtime.simulator.command(payload)
    except SimulatorUnavailable as exc:
        outcome, detail = "rejected", str(exc)
    except SimulatorRejected as exc:
        outcome, detail = "rejected", exc.detail
    async with runtime.session_factory() as session, session.begin():
        await audit.record(
            session,
            audit.audit_event(
                user,
                action="simulator.fault",
                outcome=outcome,
                now=runtime.clock.now(),
                target=f"{command.fault or 'all'}:{command.sensor or 'link'}",
                details={"command": payload, **({"error": detail} if detail else {})},
                client_ip=client_ip(request),
            ),
        )
    if result is None:
        raise ApiError(503, "simulator_unavailable", f"The simulator did not accept the command: {detail}")
    await runtime.refresh_simulator_status()
    return result


@router.get("/status", dependencies=[Depends(current_user)])
async def simulator_status(runtime: Runtime = Depends(get_runtime)) -> dict[str, Any]:
    """Which simulated faults are active right now (for display only)."""
    await runtime.refresh_simulator_status()
    return runtime.simulator_status or {"reachable": False}
