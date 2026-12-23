#!/usr/bin/env python3
"""Count false alerts during a normal run with no faults injected.

1. Reset all simulated faults and wait until every sensor is healthy with no
   open alert.
2. Note the server time and each sensor's reading counter (start).
3. Wait the full duration (default 600 s = 10 minutes), sampling every 10 s:
   - the simulator status, to prove no fault was injected during the run;
   - sensor states; and every 60 s, container CPU/memory.
4. At the end, every alert detected inside the window is a false alert
   (nothing was wrong), reported per sensor and fault type, together with the
   actual duration and the number of readings received.
5. The run is marked invalid (exit code 2) if a fault was active or the host
   suspended (server clock and monotonic clock disagree by 5 s or more).

Usage: python3 scripts/normal_run.py [--url http://127.0.0.1:8080] [--seconds 600]
"""

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from bwclient import Api, docker_stats, environment, parse_time


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--seconds", type=float, default=600.0)
    parser.add_argument("--compose-project", default="boatwatch")
    parser.add_argument("--out", default="measurements")
    args = parser.parse_args()

    api = Api(args.url)
    api.fault("reset")
    api.wait_until_calm()

    first = api.get("/sensors")
    start = parse_time(first["server_time"])
    start_counts = {s["id"]: s["counters"]["readings"] for s in first["sensors"]}
    start_mono = time.monotonic()
    print(f"normal run started at {start.isoformat()} for {args.seconds:.0f} s (no faults injected)")

    samples: list[dict[str, Any]] = []
    stats: list[dict[str, Any]] = []
    fault_seen = False
    state_counts: Counter[str] = Counter()
    while (elapsed := time.monotonic() - start_mono) < args.seconds:
        status = api.get("/simulator/status")
        faults = status.get("faults", {})
        if faults.get("silent") or faults.get("frozen") or faults.get("link_drop"):
            fault_seen = True
        sensors = api.get("/sensors")["sensors"]
        for s in sensors:
            state_counts[f"{s['id']}:{s['state']}"] += 1
        samples.append({"t": round(elapsed, 1), "states": {s["id"]: s["state"] for s in sensors}})
        if len(samples) % 6 == 1:
            stats.append({"t": round(elapsed, 1), "containers": docker_stats(args.compose_project)})
            print(f"  {elapsed:5.0f} s  states={samples[-1]['states']}")
        time.sleep(min(10.0, max(0.0, args.seconds - (time.monotonic() - start_mono))))

    last = api.get("/sensors")
    end = parse_time(last["server_time"])
    end_counts = {s["id"]: s["counters"]["readings"] for s in last["sensors"]}
    duration = (end - start).total_seconds()
    # If the host suspends, the monotonic clock stops but the server clock does
    # not: the run then contains a long gap that is not "normal operation".
    monotonic_s = time.monotonic() - start_mono
    clock_gap_s = duration - monotonic_s
    valid = abs(clock_gap_s) < 5.0 and not fault_seen

    alerts = [a for a in api.all_alerts() if start <= parse_time(a["detected_at"]) <= end]
    by_type = Counter(a["fault_type"] for a in alerts)
    by_sensor = Counter(f"{a['sensor_id']}:{a['fault_type']}" for a in alerts)
    readings = {sid: end_counts[sid] - start_counts.get(sid, 0) for sid in end_counts}

    report = {
        "environment": environment(args.compose_project),
        "window": {"start": start.isoformat(), "end": end.isoformat(), "duration_s": round(duration, 1)},
        "monotonic_duration_s": round(monotonic_s, 1),
        "valid": valid,
        "invalid_reason": None if valid else (
            f"server clock advanced {clock_gap_s:.0f} s more than the monotonic clock (host suspended?)"
            if abs(clock_gap_s) >= 5.0 else "a simulated fault was active during the run"
        ),
        "faults_injected_during_run": fault_seen,
        "false_alerts_total": len(alerts),
        "false_alerts_by_type": {t: by_type.get(t, 0) for t in ("silent", "frozen", "delayed")},
        "false_alerts_by_sensor": dict(by_sensor),
        "false_alerts": alerts,
        "readings_received": readings,
        "readings_per_second": {sid: round(n / duration, 2) for sid, n in readings.items()},
        "total_readings_per_second": round(sum(readings.values()) / duration, 2),
        "sampled_states": dict(state_counts),
        "docker_stats": stats,
    }
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    path = out / f"normal-run-{start.isoformat()[:19].replace(':', '')}.json"
    path.write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: v for k, v in report.items() if k not in ("false_alerts", "docker_stats", "environment")}, indent=2))
    print(f"raw results: {path}")
    if not valid:
        print(f"INVALID RUN: {report['invalid_reason']}. Do not report it as a normal run.")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
