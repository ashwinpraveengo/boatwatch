"""Store-and-forward uplink to the BoatWatch API over HTTP.

Every send_interval_s the uplink flushes:
  1. live readings produced since the last flush (always first), then
  2. a bounded chunk of the backlog, oldest first.

When the link is down (an injected link_drop, or the API unreachable), live
readings move to the backlog, keeping their original recorded_at. The backlog
is a bounded deque: if it fills, the oldest readings are dropped and counted.
Replaying a bounded chunk per flush keeps live data live while history is
backfilled - the single-boat version of "everyone comes back" (docs/SCALING.md).

When a link drop starts, the batch sent just before it is queued again, as a
radio would resend after a lost acknowledgement. The API must ignore those
duplicates; this makes duplicate handling part of every link-drop demo.
"""

import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx

from boatsim.config import SimConfig
from boatsim.faults import utcnow

log = logging.getLogger("boatsim.uplink")

Reading = dict[str, Any]


@dataclass
class UplinkStats:
    batches_ok: int = 0
    readings_sent: int = 0
    replayed: int = 0
    duplicates_resent: int = 0
    failed_posts: int = 0
    rejected_by_api: int = 0
    dropped_oldest: int = 0
    last_success_at: datetime | None = None
    last_error: str | None = None


class Uplink:
    def __init__(self, config: SimConfig, session_id: UUID, client: httpx.AsyncClient | None = None) -> None:
        self._cfg = config
        self._session_id = str(session_id)
        self._client = client or httpx.AsyncClient(
            base_url=config.api_url,
            timeout=config.http_timeout_s,
            headers={"X-Ingest-Token": config.ingest_token},
        )
        self._live: deque[Reading] = deque()
        self._backlog: deque[Reading] = deque()
        self._last_batch: list[Reading] = []
        self.link_down = False  # forced by the link_drop fault
        self.connected = False  # did the last POST succeed?
        self._retry_at = 0.0
        self.stats = UplinkStats()

    @property
    def backlog_size(self) -> int:
        return len(self._backlog)

    def enqueue(self, reading: Reading) -> None:
        self._live.append(reading)

    def set_link_down(self, down: bool) -> None:
        if down and not self.link_down and self._last_batch:
            self._to_backlog(list(self._last_batch))
            self.stats.duplicates_resent += len(self._last_batch)
        self.link_down = down

    def _to_backlog(self, readings: list[Reading]) -> None:
        overflow = len(self._backlog) + len(readings) - self._cfg.buffer_max
        if overflow > 0:
            for _ in range(min(overflow, len(self._backlog))):
                self._backlog.popleft()
            self.stats.dropped_oldest += overflow
            readings = readings[-self._cfg.buffer_max :]
        self._backlog.extend(readings)

    async def flush(self) -> None:
        live = list(self._live)
        self._live.clear()
        if self.link_down:
            self._to_backlog(live)
            return
        loop = asyncio.get_running_loop()
        if not self.connected and loop.time() < self._retry_at:
            self._to_backlog(live)  # API was unreachable; wait before retrying
            return
        for start in range(0, len(live), self._cfg.max_batch):
            chunk = live[start : start + self._cfg.max_batch]
            if not await self._post(chunk):
                self._to_backlog(live[start:])
                return
            self._last_batch = chunk
        if self._backlog:
            n = min(self._cfg.replay_per_flush, len(self._backlog))
            chunk = [self._backlog.popleft() for _ in range(n)]
            if await self._post(chunk):
                self.stats.replayed += len(chunk)
            else:
                self._backlog.extendleft(reversed(chunk))

    async def _post(self, readings: list[Reading]) -> bool:
        try:
            response = await self._client.post(
                "/internal/ingest", json={"session_id": self._session_id, "readings": readings}
            )
        except httpx.HTTPError as exc:
            return self._failed(f"{type(exc).__name__}")
        if response.status_code == 200:
            body = response.json()
            self.stats.rejected_by_api += len(body.get("rejected", []))
            for r in body.get("rejected", [])[:3]:
                log.warning("API rejected reading: %s", r)
            self.stats.batches_ok += 1
            self.stats.readings_sent += len(readings)
            self.stats.last_success_at = utcnow()
            if not self.connected:
                log.info("uplink connected")
            self.connected = True
            return True
        if response.status_code == 422:
            # The whole batch is malformed; retrying would fail forever.
            self.stats.rejected_by_api += len(readings)
            log.error("API refused batch as malformed: %s", response.text[:300])
            return True
        return self._failed(f"HTTP {response.status_code}")

    def _failed(self, reason: str) -> bool:
        if self.connected:
            log.warning("uplink lost: %s; buffering", reason)
        self.connected = False
        self.stats.failed_posts += 1
        self.stats.last_error = reason
        self._retry_at = asyncio.get_running_loop().time() + 1.0
        return False

    async def close(self) -> None:
        await self._client.aclose()

    def snapshot(self) -> dict[str, Any]:
        s = self.stats
        return {
            "connected": self.connected,
            "link_down": self.link_down,
            "backlog": len(self._backlog),
            "backlog_max": self._cfg.buffer_max,
            "replay_rate_per_s": round(self._cfg.replay_per_flush / self._cfg.send_interval_s),
            "readings_sent": s.readings_sent,
            "replayed": s.replayed,
            "duplicates_resent": s.duplicates_resent,
            "dropped_oldest": s.dropped_oldest,
            "rejected_by_api": s.rejected_by_api,
            "failed_posts": s.failed_posts,
            "last_success_at": s.last_success_at.isoformat() if s.last_success_at else None,
            "last_error": s.last_error,
        }
