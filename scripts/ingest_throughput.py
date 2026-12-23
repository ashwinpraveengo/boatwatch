#!/usr/bin/env python3
"""Rough ingest ceiling: POST batches of motion readings as fast as possible.

Uses a fresh session id so nothing collides with the simulator. Readings are
stamped "now", so they count as on-time live data. Run only against an
isolated stack: it floods the database with synthetic motion readings.

Usage: python3 scripts/ingest_throughput.py --url http://127.0.0.1:8092 --seconds 20 --batch 500 --workers 4
"""

import argparse
import json
import threading
import time
import urllib.request
import uuid
from datetime import UTC, datetime


def worker(url: str, token: str, batch: int, deadline: float, counts: list[int], idx: int) -> None:
    session = str(uuid.uuid4())
    seq = 0
    while time.monotonic() < deadline:
        now = datetime.now(UTC).isoformat()
        readings = [
            {"sensor_id": "motion", "seq": seq + i, "recorded_at": now,
             "payload": {"roll_deg": (seq + i) % 90 * 0.01, "pitch_deg": 0.0, "yaw_rate_dps": 0.0,
                         "accel_x_ms2": 0.0, "accel_y_ms2": 0.0, "accel_z_ms2": 9.81}}
            for i in range(batch)
        ]  # fmt: skip
        seq += batch
        req = urllib.request.Request(  # noqa: S310
            url + "/internal/ingest",
            data=json.dumps({"session_id": session, "readings": readings}).encode(),
            headers={"Content-Type": "application/json", "X-Ingest-Token": token},
        )
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
            counts[idx] += json.load(r)["accepted"]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default="http://127.0.0.1:8092")
    p.add_argument("--token", default="demo-ingest-token")
    p.add_argument("--seconds", type=float, default=20)
    p.add_argument("--batch", type=int, default=500)
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    counts = [0] * a.workers
    start = time.monotonic()
    deadline = start + a.seconds
    threads = [threading.Thread(target=worker, args=(a.url, a.token, a.batch, deadline, counts, i)) for i in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.monotonic() - start
    total = sum(counts)
    print(json.dumps({"workers": a.workers, "batch": a.batch, "seconds": round(elapsed, 1),
                      "readings": total, "readings_per_s": round(total / elapsed)}))  # fmt: skip


if __name__ == "__main__":
    main()
