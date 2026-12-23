"""Alert lifecycle: open, de-duplicate, resolve, acknowledge.

An alert is one incident of one fault type on one sensor:

    detected ──(fault clear for recovery_hold_s)──> resolved
        │                                              │
        └──── acknowledged (any time, once) ───────────┘

* Acknowledging records that a person has seen the alert. It does NOT resolve
  it; only the detector can, once the telemetry shows the fault has cleared.
* While an incident is open, the same fault on the same sensor never creates
  a second alert (in memory here, and by the partial unique index
  uq_alert_one_open in the database).
* A fault that clears and later returns is a new incident with a new alert.
* Recovery needs positive evidence: a check that is UNKNOWN (e.g. a frozen
  sensor that has since gone silent) keeps the alert open.
"""

import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Alert
from app.detection.types import Assessment, Check, Condition, FaultType
from app.sensors import SENSORS
from app.services import audit
from app.services.audit import Actor

log = logging.getLogger("boatwatch.alerts")

SEVERITY: dict[FaultType, str] = {
    FaultType.SILENT: "critical",  # no data at all
    FaultType.FROZEN: "critical",  # data that looks fine but is not real
    FaultType.DELAYED: "warning",  # data is real but old; live value is unaffected
}

Key = tuple[str, FaultType]


class AlertNotFound(Exception):
    pass


class AlreadyAcknowledged(Exception):
    def __init__(self, alert: Alert) -> None:
        super().__init__(f"alert {alert.id} already acknowledged")
        self.alert = alert


class AlertManager:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory
        self._open: dict[Key, Alert] = {}
        self._clear_since: dict[Key, datetime] = {}
        self._active_details: dict[Key, Mapping[str, Any]] = {}
        self._listeners: list[Callable[[], None]] = []
        self.version = 0  # bumped on every change; clients re-fetch history when it moves

    def subscribe(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def _changed(self) -> None:
        self.version += 1
        for listener in self._listeners:
            listener()

    # -- queries ---------------------------------------------------------------

    def open_alerts(self) -> list[Alert]:
        return sorted(self._open.values(), key=lambda a: a.detected_at, reverse=True)

    async def load_open(self) -> None:
        """Resume incidents that were open when the API last stopped."""
        async with self._sf() as session:
            rows = (await session.execute(select(Alert).where(Alert.resolved_at.is_(None)))).scalars().all()
        self._open = {(a.sensor_id, FaultType(a.fault_type)): a for a in rows}
        self._changed()

    # -- detector -> alerts -------------------------------------------------------

    async def sync(self, assessments: Iterable[Assessment], now: datetime) -> None:
        for a in assessments:
            hold = SENSORS[a.sensor_id].recovery_hold_s
            for fault, check in a.checks.items():
                key = (a.sensor_id, fault)
                try:
                    await self._apply(key, check, hold, now)
                except SQLAlchemyError:
                    # Database briefly unavailable: keep in-memory state unchanged
                    # and retry on the next watchdog tick.
                    log.exception("alert update failed for %s/%s; will retry", *key)

    async def _apply(self, key: Key, check: Check, hold_s: float, now: datetime) -> None:
        if check.condition is Condition.ACTIVE:
            self._clear_since.pop(key, None)
            self._active_details[key] = check.details
            if key not in self._open:
                await self._open_alert(key, check, now)
        elif check.condition is Condition.CLEAR:
            if key in self._open:
                since = self._clear_since.setdefault(key, now)
                if (now - since).total_seconds() >= hold_s:
                    await self._resolve(key, since)
        else:  # UNKNOWN: no evidence either way; do not open, do not resolve
            self._clear_since.pop(key, None)

    async def _open_alert(self, key: Key, check: Check, now: datetime) -> None:
        sensor_id, fault = key
        async with self._sf() as session, session.begin():
            result = await session.execute(
                insert(Alert)
                .values(
                    sensor_id=sensor_id,
                    fault_type=fault.value,
                    severity=SEVERITY[fault],
                    message=check.reason or fault.value,
                    details=dict(check.details),
                    detected_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=["sensor_id", "fault_type"], index_where=Alert.resolved_at.is_(None)
                )
                .returning(Alert)
            )
            alert = result.scalar_one_or_none()
            if alert is None:
                # Another process already holds the open incident; adopt it.
                alert = (
                    await session.execute(
                        select(Alert).where(
                            Alert.sensor_id == sensor_id,
                            Alert.fault_type == fault.value,
                            Alert.resolved_at.is_(None),
                        )
                    )
                ).scalar_one()
        self._open[key] = alert
        log.warning("ALERT %s %s: %s", sensor_id, fault.value, alert.message)
        self._changed()

    async def _resolve(self, key: Key, resolved_at: datetime) -> None:
        alert = self._open[key]
        summary = {"final": dict(self._active_details.get(key, {}))}
        async with self._sf() as session, session.begin():
            updated = (
                await session.execute(
                    update(Alert)
                    .where(Alert.id == alert.id, Alert.resolved_at.is_(None))
                    .values(
                        resolved_at=max(resolved_at, alert.detected_at),
                        details=Alert.details.op("||")(literal(summary, JSONB)),
                    )
                    .returning(Alert)
                )
            ).scalar_one_or_none()
        del self._open[key]
        self._clear_since.pop(key, None)
        self._active_details.pop(key, None)
        log.info("RECOVERED %s %s (alert %s)", key[0], key[1].value, alert.id)
        if updated is not None:
            self._changed()

    # -- people -> alerts -----------------------------------------------------------

    async def acknowledge(self, alert_id: int, actor: Actor, now: datetime, client_ip: str | None) -> Alert:
        """Acknowledge once, atomically, with an audit record in the same transaction.

        The conditional UPDATE (... WHERE acknowledged_at IS NULL) means that
        when two operators click at the same moment, PostgreSQL's row lock lets
        exactly one of them win; the other sees zero rows updated and gets a
        conflict. No read-then-write race is possible.
        """
        async with self._sf() as session, session.begin():
            alert = (
                await session.execute(
                    update(Alert)
                    .where(Alert.id == alert_id, Alert.acknowledged_at.is_(None))
                    .values(acknowledged_at=now, acknowledged_by_id=actor.id, acknowledged_by_username=actor.username)
                    .returning(Alert)
                )
            ).scalar_one_or_none()
            if alert is None:
                existing = await session.get(Alert, alert_id)
                if existing is None:
                    raise AlertNotFound(alert_id)
                # Detach it first: leaving the block rolls back, and a rollback
                # expires every object still attached to the session.
                session.expunge(existing)
                raise AlreadyAcknowledged(existing)
            await audit.record(
                session,
                audit.audit_event(
                    actor,
                    action="alert.acknowledge",
                    outcome="success",
                    now=now,
                    target=f"alert:{alert.id}",
                    details={
                        "sensor_id": alert.sensor_id,
                        "fault_type": alert.fault_type,
                        "fault_active": alert.resolved_at is None,
                    },
                    client_ip=client_ip,
                ),
            )
        key = (alert.sensor_id, FaultType(alert.fault_type))
        if key in self._open and self._open[key].id == alert.id:
            self._open[key] = alert
        self._changed()
        return alert


async def list_alerts(session: AsyncSession, past_limit: int) -> tuple[list[Alert], list[Alert]]:
    open_rows = (
        (await session.execute(select(Alert).where(Alert.resolved_at.is_(None)).order_by(Alert.detected_at.desc())))
        .scalars()
        .all()
    )
    past_rows = (
        (
            await session.execute(
                select(Alert)
                .where(Alert.resolved_at.is_not(None))
                .order_by(Alert.detected_at.desc(), Alert.id.desc())
                .limit(past_limit)
            )
        )
        .scalars()
        .all()
    )
    return list(open_rows), list(past_rows)


async def count_unacknowledged(session: AsyncSession) -> int:
    return int(
        (
            await session.execute(select(func.count()).select_from(Alert).where(Alert.acknowledged_at.is_(None)))
        ).scalar_one()
    )
