"""Simulator settings from BOATSIM_* environment variables."""

import os
from dataclasses import dataclass


def _env(name: str, default: str) -> str:
    return os.environ.get(f"BOATSIM_{name}", default)


@dataclass(frozen=True)
class SimConfig:
    seed: int = 20261215
    api_url: str = "http://api:8000"
    ingest_token: str = "demo-ingest-token"  # noqa: S105 - documented demo default
    control_token: str = "demo-control-token"  # noqa: S105 - documented demo default
    send_interval_s: float = 0.1  # how often the uplink flushes a batch
    max_batch: int = 500
    buffer_max: int = 50_000  # readings held while the link is down (~38 min at 22/s)
    replay_per_flush: int = 20  # backlog readings replayed per flush (200/s, ~9x real time)
    http_timeout_s: float = 2.0
    gps_hz: float = 1.0
    battery_hz: float = 1.0
    motion_hz: float = 20.0
    origin_lat: float = 13.05  # patrol area off the Chennai coast
    origin_lon: float = 80.31
    initial_soc_pct: float = 86.0

    @classmethod
    def from_env(cls) -> "SimConfig":
        d = cls()
        return cls(
            seed=int(_env("SEED", str(d.seed))),
            api_url=_env("API_URL", d.api_url),
            ingest_token=_env("INGEST_TOKEN", d.ingest_token),
            control_token=_env("CONTROL_TOKEN", d.control_token),
            send_interval_s=float(_env("SEND_INTERVAL_S", str(d.send_interval_s))),
            buffer_max=int(_env("BUFFER_MAX", str(d.buffer_max))),
            replay_per_flush=int(_env("REPLAY_PER_FLUSH", str(d.replay_per_flush))),
            initial_soc_pct=float(_env("INITIAL_SOC_PCT", str(d.initial_soc_pct))),
        )

    @property
    def rates(self) -> dict[str, float]:
        return {"gps": self.gps_hz, "battery": self.battery_hz, "motion": self.motion_hz}
