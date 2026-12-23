from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.db.models import AuditEvent
from app.deps import get_runtime, require_operator
from app.runtime import Runtime
from app.schemas import AuditEventOut, AuditResponse

router = APIRouter(tags=["audit"])


@router.get(
    "/audit",
    response_model=AuditResponse,
    dependencies=[Depends(require_operator("audit.read", "read the audit log"))],
)
async def list_audit(
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    runtime: Runtime = Depends(get_runtime),
) -> AuditResponse:
    """Newest audit events first (acknowledgements, fault commands, refusals)."""
    async with runtime.session_factory() as session:
        rows = (await session.execute(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit))).scalars().all()
    return AuditResponse(
        events=[
            AuditEventOut(
                id=e.id,
                occurred_at=e.occurred_at,
                username=e.username,
                role=e.role,
                action=e.action,
                target=e.target,
                outcome=e.outcome,
                details=e.details or {},
            )
            for e in rows
        ]
    )
