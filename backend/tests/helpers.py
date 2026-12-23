"""Builders for readings used across tests."""

import itertools
import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from app.detection.types import Observation

T0 = datetime(2026, 12, 23, 10, 0, 0, tzinfo=UTC)
SESSION = UUID("00000000-0000-0000-0000-000000000001")
_ids = itertools.count(1)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def obs(
    sensor_id: str,
    recorded_s: float,
    payload: dict[str, Any],
    received_s: float | None = None,
    seq: int = 0,
    session: UUID = SESSION,
) -> Observation:
    """An observation recorded at T0+recorded_s and received at T0+received_s
    (default: 50 ms later, a normal transport delay)."""
    return Observation(
        reading_id=next(_ids),
        sensor_id=sensor_id,
        session_id=session,
        seq=seq,
        recorded_at=at(recorded_s),
        received_at=at(recorded_s + 0.05 if received_s is None else received_s),
        payload=payload,
    )


def motion_payload(rng: random.Random) -> dict[str, float]:
    """A jittering IMU sample (noise well above the 0.01 / 0.001 resolution)."""
    return {
        "roll_deg": round(rng.gauss(2.0, 0.3), 2),
        "pitch_deg": round(rng.gauss(-1.0, 0.3), 2),
        "yaw_rate_dps": round(rng.gauss(0.0, 0.2), 2),
        "accel_x_ms2": round(rng.gauss(0.0, 0.02), 3),
        "accel_y_ms2": round(rng.gauss(0.0, 0.02), 3),
        "accel_z_ms2": round(rng.gauss(9.81, 0.03), 3),
    }


FROZEN_MOTION = {
    "roll_deg": 2.12,
    "pitch_deg": -0.87,
    "yaw_rate_dps": 0.05,
    "accel_x_ms2": 0.011,
    "accel_y_ms2": -0.004,
    "accel_z_ms2": 9.803,
}


def gps_payload(t: float, sog_kn: float = 4.0) -> dict[str, float | int]:
    """A boat heading north at sog_kn: latitude grows ~2e-5 deg/s at 4 kn."""
    metres_per_s = sog_kn * 0.514444
    return {
        "lat": round(13.05 + t * metres_per_s / 111_320, 6),
        "lon": 80.3,
        "sog_kn": sog_kn,
        "cog_deg": 0.0,
        "satellites": 11,
    }


def battery_payload(soc: float, current: float, voltage: float = 25.6) -> dict[str, float]:
    return {"soc_pct": soc, "voltage_v": voltage, "current_a": current, "temp_c": 28.0}


def new_session() -> UUID:
    return uuid4()
