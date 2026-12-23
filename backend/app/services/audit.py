"""Append-only audit log of security-relevant actions."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditEvent


@dataclass(frozen=True)
class Actor:
    id: int
    username: str
    display_name: str
    role: str


def audit_event(
    actor: Actor,
    action: str,
    outcome: str,
    now: datetime,
    target: str | None = None,
    details: dict[str, Any] | None = None,
    client_ip: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        occurred_at=now,
        user_id=actor.id,
        username=actor.username,
        role=actor.role,
        action=action,
        target=target,
        outcome=outcome,
        details=details or {},
        client_ip=client_ip,
    )


async def record(session: AsyncSession, event: AuditEvent) -> None:
    """Add an event inside the caller's transaction."""
    session.add(event)
    await session.flush()
