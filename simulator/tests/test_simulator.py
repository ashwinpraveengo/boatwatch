"""Simulator: determinism, believable values, faults and store-and-forward."""

import asyncio
import itertools
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest

from boatsim.config import SimConfig
from boatsim.engine import Simulator
from boatsim.faults import FaultError, FaultState
from boatsim.models import BatteryModel, GpsModel, MotionModel
from boatsim.uplink import Uplink

T0 = datetime(2026, 12, 23, 10, tzinfo=UTC)


class Recorder:
    """Fake API: records every POSTed batch; can be told to fail."""

    def __init__(self) -> None:
        self.batches: list[list[dict[str, Any]]] = []
        self.fail = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.fail:
            raise httpx.ConnectError("down")
        body = json.loads(request.content)
        self.batches.append(body["readings"])
        return httpx.Response(200, json={"accepted": len(body["readings"]), "duplicates": 0, "rejected": []})

    @property
    def readings(self) -> list[dict[str, Any]]:
        return [r for b in self.batches for r in b]


def make_sim(recorder: Recorder, **overrides: Any) -> Simulator:
    config = SimConfig(**overrides)
    client = httpx.AsyncClient(base_url="http://api", transport=httpx.MockTransport(recorder.handler))
    session = UUID(int=1)
    return Simulator(config, uplink=Uplink(config, session, client), session_id=session)


def emit_seconds(
    sim: Simulator, start_s: float, seconds: float, sensors: tuple[str, ...] = ("gps", "battery", "motion")
) -> None:
    """Emit readings as the sample loops would, but on a synthetic clock."""
    for sensor in sensors:
        period = 1.0 / sim.config.rates[sensor]
        first = round(start_s / period)
        for n in range(first, first + round(seconds / period)):
            sim.emit(sensor, n, T0 + timedelta(seconds=n * period))


class TestModels:
    def test_same_seed_same_values_different_seed_different_values(self) -> None:
        a = [MotionModel(42, 20).sample(n) for n in range(5)]
        b = [MotionModel(42, 20).sample(n) for n in range(5)]
        c = [MotionModel(43, 20).sample(n) for n in range(5)]
        assert a == b
        assert a != c

    def test_sample_n_is_the_same_even_if_earlier_samples_were_skipped(self) -> None:
        full = MotionModel(7, 20)
        values = [full.sample(n) for n in range(50)]
        skipping = MotionModel(7, 20)
        assert skipping.sample(49) == values[49]

    def test_motion_always_jitters(self) -> None:
        m = MotionModel(1, 20)
        samples = [m.sample(n) for n in range(20 * 600)]
        assert all(a != b for a, b in itertools.pairwise(samples))

    def test_gps_moves_every_second_at_plausible_speed(self) -> None:
        g = GpsModel(1, 1, 13.05, 80.31)
        fixes = [g.sample(n) for n in range(600)]
        assert all((a["lat"], a["lon"]) != (b["lat"], b["lon"]) for a, b in itertools.pairwise(fixes))
        assert all(3.0 < f["sog_kn"] < 5.0 for f in fixes)
        assert all(13.04 < f["lat"] < 13.06 for f in fixes)

    def test_battery_drains_slowly_and_soc_sits_still_between_steps(self) -> None:
        b = BatteryModel(1, 1, 86.0)
        samples = [b.sample(n) for n in range(600)]
        assert samples[0]["soc_pct"] == 86.0
        assert 84.0 < samples[-1]["soc_pct"] < 85.0  # ~1.6 % in 10 minutes
        socs = [s["soc_pct"] for s in samples]
        longest_run = max(len(list(g)) for g in _runs(socs))
        assert 30 <= longest_run <= 45  # steady for ~38 s at a time: legitimately "frozen-looking"

    def test_battery_charges_instead_of_running_flat(self) -> None:
        b = BatteryModel(1, 1, 20.5)
        samples = [b.sample(n) for n in range(3600)]
        assert min(s["soc_pct"] for s in samples) >= 19.9
        assert samples[-1]["current_a"] < 0  # charging


def _runs(values: list[float]) -> list[list[float]]:
    runs: list[list[float]] = [[values[0]]]
    for v in values[1:]:
        if v == runs[-1][-1]:
            runs[-1].append(v)
        else:
            runs.append([v])
    return runs


class TestFaults:
    async def test_normal_rate_is_22_readings_per_second(self) -> None:
        rec = Recorder()
        sim = make_sim(rec)
        emit_seconds(sim, 0, 10)
        await sim.uplink.flush()
        counts = {s: sum(1 for r in rec.readings if r["sensor_id"] == s) for s in ("gps", "battery", "motion")}
        assert counts == {"gps": 10, "battery": 10, "motion": 200}

    async def test_silent_sensor_sends_nothing_others_continue_and_seq_gap_shows(self) -> None:
        rec = Recorder()
        sim = make_sim(rec)
        emit_seconds(sim, 0, 2)
        sim.command("start", "silent", "gps")
        emit_seconds(sim, 2, 3)
        sim.command("stop", "silent", "gps")
        emit_seconds(sim, 5, 1)
        await sim.uplink.flush()
        gps_seqs = [r["seq"] for r in rec.readings if r["sensor_id"] == "gps"]
        assert gps_seqs == [0, 1, 5]
        assert sum(1 for r in rec.readings if r["sensor_id"] == "battery") == 6

    async def test_frozen_sensor_repeats_payload_with_advancing_seq_and_time(self) -> None:
        rec = Recorder()
        sim = make_sim(rec)
        emit_seconds(sim, 0, 1, ("motion",))
        sim.command("start", "frozen", "motion")
        emit_seconds(sim, 1, 1, ("motion",))
        sim.command("stop", "frozen", "motion")
        emit_seconds(sim, 2, 1, ("motion",))
        await sim.uplink.flush()
        motion = rec.readings
        frozen = motion[20:40]
        assert all(r["payload"] == motion[19]["payload"] for r in frozen)
        assert [r["seq"] for r in frozen] == list(range(20, 40))
        assert len({r["recorded_at"] for r in frozen}) == 20
        assert motion[40]["payload"] != motion[19]["payload"]  # normal variation resumes

    async def test_link_drop_buffers_with_original_timestamps_and_replays_live_first(self) -> None:
        rec = Recorder()
        sim = make_sim(rec, replay_per_flush=50)
        emit_seconds(sim, 0, 1, ("gps",))
        await sim.uplink.flush()
        sim.command("start", "link_drop", None)
        emit_seconds(sim, 1, 30, ("gps",))  # 30 fixes produced while down
        await sim.uplink.flush()
        assert sim.uplink.backlog_size == 31  # 30 + the last batch queued again
        rec.batches.clear()
        changed, message = sim.command("stop", "link_drop", None)
        assert changed and "replaying 31" in message
        emit_seconds(sim, 31, 1, ("gps",))  # a live reading after reconnection
        await sim.uplink.flush()
        live_batch, replay_batch = rec.batches
        assert [r["seq"] for r in live_batch] == [31]  # live first
        assert [r["seq"] for r in replay_batch] == [0, *range(1, 31)]  # then oldest first
        assert replay_batch[1]["recorded_at"] == (T0 + timedelta(seconds=1)).isoformat()

    async def test_backlog_is_bounded_and_counts_what_it_drops(self) -> None:
        rec = Recorder()
        sim = make_sim(rec, buffer_max=100)
        sim.command("start", "link_drop", None)
        emit_seconds(sim, 0, 10, ("motion",))  # 200 readings into a 100-slot buffer
        await sim.uplink.flush()
        assert sim.uplink.backlog_size == 100
        assert sim.uplink.stats.dropped_oldest == 100

    async def test_unreachable_api_is_treated_like_a_link_drop(self) -> None:
        rec = Recorder()
        sim = make_sim(rec)
        rec.fail = True
        emit_seconds(sim, 0, 2, ("gps",))
        await sim.uplink.flush()
        assert not sim.uplink.connected and sim.uplink.backlog_size == 2
        rec.fail = False
        sim.uplink._retry_at = 0.0  # skip the 1 s retry wait
        await sim.uplink.flush()
        assert sim.uplink.connected and sim.uplink.backlog_size == 0

    def test_commands_are_idempotent_and_validated(self) -> None:
        state = FaultState()
        now = datetime.now(UTC)
        assert state.start("silent", "gps", now) is True
        assert state.start("silent", "gps", now) is False
        assert state.stop("frozen", "gps") is False
        with pytest.raises(FaultError, match="whole link"):
            state.start("link_drop", "gps", now)
        with pytest.raises(FaultError, match="needs a valid 'sensor'"):
            state.start("frozen", "radar", now)
        assert state.reset() == ["silent:gps"]

    async def test_sample_loop_keeps_rate_without_drift(self) -> None:
        rec = Recorder()
        sim = make_sim(rec, motion_hz=200.0)
        task = asyncio.create_task(sim._sample_loop("motion", sim.models["motion"]))
        await asyncio.sleep(0.5)
        task.cancel()
        produced = sim.generated["motion"] + sim.missed_slots["motion"]
        assert 95 <= produced <= 102  # 200 Hz for 0.5 s
