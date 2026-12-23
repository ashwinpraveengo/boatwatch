from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request

from app.deps import client_ip, current_user, get_runtime, require_operator
from app.errors import ApiError
from app.runtime import Runtime
from app.schemas import AcknowledgeResponse, AlertsResponse
from app.services.alerts import AlertNotFound, AlreadyAcknowledged, count_unacknowledged, list_alerts
from app.services.audit import Actor
from app.services.views import alert_view

router = APIRouter(tags=["alerts"])


@router.get("/alerts", response_model=AlertsResponse, dependencies=[Depends(current_user)])
async def get_alerts(
    limit: Annotated[int, Query(ge=1, le=500, description="Maximum number of past alerts.")] = 100,
    runtime: Runtime = Depends(get_runtime),
) -> AlertsResponse:
    """Open alerts (fault still active) and past alerts (fault recovered)."""
    async with runtime.session_factory() as session:
        open_rows, past_rows = await list_alerts(session, limit)
        unacknowledged = await count_unacknowledged(session)
    return AlertsResponse(
        server_time=runtime.clock.now(),
        open=[alert_view(a) for a in open_rows],
        past=[alert_view(a) for a in past_rows],
        unacknowledged=unacknowledged,
    )


@router.post("/alerts/{alert_id}/acknowledge", response_model=AcknowledgeResponse)
async def acknowledge_alert(
    request: Request,
    alert_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    user: Actor = Depends(require_operator("alert.acknowledge", "acknowledge alerts")),
    runtime: Runtime = Depends(get_runtime),
) -> AcknowledgeResponse:
    """Operators only. Records who acknowledged and when; does not clear the fault."""
    try:
        alert = await runtime.alerts.acknowledge(alert_id, user, runtime.clock.now(), client_ip(request))
    except AlertNotFound:
        raise ApiError(404, "alert_not_found", f"Alert {alert_id} does not exist.") from None
    except AlreadyAcknowledged as exc:
        a = exc.alert
        raise ApiError(
            409,
            "already_acknowledged",
            f"Alert {alert_id} was already acknowledged by {a.acknowledged_by_username} "
            f"at {a.acknowledged_at.isoformat() if a.acknowledged_at else '?'}.",
            alert=alert_view(a).model_dump(mode="json"),
        ) from None
    note = (
        "Acknowledged. The fault is still active; the alert closes when the sensor recovers."
        if alert.resolved_at is None
        else "Acknowledged. The fault had already recovered."
    )
    return AcknowledgeResponse(alert=alert_view(alert), message=note)
