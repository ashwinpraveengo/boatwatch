"""Injected fault state.

silent    - one sensor stops transmitting. It keeps sampling, so its sequence
            numbers jump when it comes back (the gap is visible to the API).
frozen    - one sensor keeps transmitting with advancing timestamps and
            sequence numbers, but repeats the payload it last sent.
link_drop - the whole radio link is down: every sensor keeps sampling and the
            uplink buffers the readings with their original recorded_at.

Faults may be combined (e.g. GPS frozen while the link is down). If a sensor
is both silent and frozen, silent wins: nothing is sent.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

SENSORS = ("gps", "battery", "motion")
FAULTS = ("silent", "frozen", "link_drop")


class FaultError(ValueError):
    pass


@dataclass
class FaultState:
    silent: dict[str, datetime] = field(default_factory=dict)  # sensor -> started_at
    frozen: dict[str, datetime] = field(default_factory=dict)
    link_drop: datetime | None = None

    def is_active(self, fault: str, sensor: str | None) -> bool:
        if fault == "link_drop":
            return self.link_drop is not None
        return sensor in (self.silent if fault == "silent" else self.frozen)

    def start(self, fault: str, sensor: str | None, now: datetime) -> bool:
        """Returns False if the fault was already active (idempotent)."""
        validate(fault, sensor)
        if self.is_active(fault, sensor):
            return False
        if fault == "link_drop":
            self.link_drop = now
        else:
            assert sensor is not None
            (self.silent if fault == "silent" else self.frozen)[sensor] = now
        return True

    def stop(self, fault: str, sensor: str | None) -> bool:
        validate(fault, sensor)
        if not self.is_active(fault, sensor):
            return False
        if fault == "link_drop":
            self.link_drop = None
        else:
            assert sensor is not None
            del (self.silent if fault == "silent" else self.frozen)[sensor]
        return True

    def reset(self) -> list[str]:
        stopped = [f"silent:{s}" for s in self.silent] + [f"frozen:{s}" for s in self.frozen]
        if self.link_drop is not None:
            stopped.append("link_drop")
        self.silent.clear()
        self.frozen.clear()
        self.link_drop = None
        return stopped

    def snapshot(self) -> dict[str, object]:
        def iso(d: dict[str, datetime]) -> dict[str, str]:
            return {k: v.isoformat() for k, v in sorted(d.items())}

        return {
            "silent": iso(self.silent),
            "frozen": iso(self.frozen),
            "link_drop": self.link_drop.isoformat() if self.link_drop else None,
        }


def validate(fault: str, sensor: str | None) -> None:
    if fault not in FAULTS:
        raise FaultError(f"unknown fault '{fault}' (one of: {', '.join(FAULTS)})")
    if fault == "link_drop":
        if sensor is not None:
            raise FaultError("'link_drop' affects the whole link; do not send 'sensor'")
        return
    if sensor not in SENSORS:
        raise FaultError(f"'{fault}' needs a valid 'sensor' (one of: {', '.join(SENSORS)})")


def utcnow() -> datetime:
    return datetime.now(UTC)
