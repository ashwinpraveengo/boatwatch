"""Samplers and fault application.

Each sensor runs its own asyncio task on a monotonic schedule
(t0 + n * period), so the rate does not drift over hours: a late wake-up
shortens the next sleep instead of pushing every later sample back. If the
process stalls for more than a whole period, missed slots are skipped and
counted rather than emitted in a burst with fake timestamps.

recorded_at is the wall-clock (UTC) time at which the sample is taken.
"""

import asyncio
import logging
from collections import Counter
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from boatsim.config import SimConfig
from boatsim.faults import FaultState, utcnow
from boatsim.models import BatteryModel, GpsModel, MotionModel, SensorModel
from boatsim.uplink import Uplink

log = logging.getLogger("boatsim.engine")


class Simulator:
    def __init__(self, config: SimConfig, uplink: Uplink | None = None, session_id: UUID | None = None) -> None:
        self.config = config
        # A new stream identity per process start: sequence numbers restart at
        # 0, but (sensor, session, seq) never collides with an earlier run.
        self.session_id = session_id or uuid4()
        self.started_at = utcnow()
        self.models: dict[str, SensorModel] = {
            "gps": GpsModel(config.seed, config.gps_hz, config.origin_lat, config.origin_lon),
            "battery": BatteryModel(config.seed, config.battery_hz, config.initial_soc_pct),
            "motion": MotionModel(config.seed, config.motion_hz),
        }
        self.uplink = uplink or Uplink(config, self.session_id)
        self.faults = FaultState()
        self._last_sent: dict[str, dict[str, Any]] = {}
        self.generated: Counter[str] = Counter()
        self.suppressed: Counter[str] = Counter()  # not sent because silent
        self.missed_slots: Counter[str] = Counter()
        self._tasks: list[asyncio.Task[None]] = []

    # -- lifecycle -------------------------------------------------------------

    def start(self) -> None:
        for name, model in self.models.items():
            self._tasks.append(asyncio.create_task(self._sample_loop(name, model), name=f"sample-{name}"))
        self._tasks.append(asyncio.create_task(self._flush_loop(), name="uplink"))
        log.info("simulator started: session %s, seed %d", self.session_id, self.config.seed)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.uplink.close()

    # -- sampling --------------------------------------------------------------

    def emit(self, sensor: str, seq: int, recorded_at: datetime) -> None:
        """Take sample `seq` of `sensor` and apply any active faults to it."""
        payload = self.models[sensor].sample(seq)
        self.generated[sensor] += 1
        if sensor in self.faults.silent:
            self.suppressed[sensor] += 1
            return
        if sensor in self.faults.frozen and sensor in self._last_sent:
            payload = self._last_sent[sensor]  # same values, new timestamp and seq
        else:
            self._last_sent[sensor] = payload
        self.uplink.enqueue(
            {"sensor_id": sensor, "seq": seq, "recorded_at": recorded_at.isoformat(), "payload": payload}
        )

    async def _sample_loop(self, sensor: str, model: SensorModel) -> None:
        loop = asyncio.get_running_loop()
        period = model.period_s
        t0 = loop.time()
        n = 0
        while True:
            target = t0 + n * period
            delay = target - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
            elif -delay > period:
                skipped = int(-delay // period)
                self.missed_slots[sensor] += skipped
                n += skipped
            self.emit(sensor, n, utcnow())
            n += 1

    async def _flush_loop(self) -> None:
        loop = asyncio.get_running_loop()
        interval = self.config.send_interval_s
        next_run = loop.time()
        while True:
            next_run += interval
            await asyncio.sleep(max(0.0, next_run - loop.time()))
            try:
                await self.uplink.flush()
            except Exception:
                log.exception("uplink flush failed")

    # -- control ---------------------------------------------------------------

    def command(self, action: str, fault: str | None, sensor: str | None) -> tuple[bool, str]:
        """Apply a fault command. Returns (changed, human message)."""
        now = utcnow()
        if action == "reset":
            stopped = self.faults.reset()
            self.uplink.set_link_down(False)
            return bool(stopped), ("Stopped: " + ", ".join(stopped)) if stopped else "No faults were active."
        assert fault is not None
        label = "Link drop" if fault == "link_drop" else f"{sensor} {fault}"
        if action == "start":
            changed = self.faults.start(fault, sensor, now)
            if fault == "link_drop":
                self.uplink.set_link_down(True)
            return changed, (f"Started: {label}." if changed else f"{label} is already active.")
        changed = self.faults.stop(fault, sensor)
        if fault == "link_drop":
            self.uplink.set_link_down(False)
            if changed:
                return True, f"Link restored: replaying {self.uplink.backlog_size} buffered readings, live first."
        return changed, (f"Stopped: {label}." if changed else f"{label} was not active.")

    def status(self) -> dict[str, Any]:
        uptime = (utcnow() - self.started_at).total_seconds()
        return {
            "session_id": str(self.session_id),
            "seed": self.config.seed,
            "started_at": self.started_at.isoformat(),
            "uptime_s": round(uptime, 1),
            "rates_hz": self.config.rates,
            "expected_readings_per_s": sum(self.config.rates.values()),
            "faults": self.faults.snapshot(),
            "link": self.uplink.snapshot(),
            "generated": dict(self.generated),
            "suppressed": dict(self.suppressed),
            "missed_slots": dict(self.missed_slots),
        }
