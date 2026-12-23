#!/usr/bin/env python3
"""Measure how long each fault takes to raise an alert.

For every trial:
  1. wait until all sensors are healthy and no alert is open,
  2. start the fault through POST /simulator/faults and take the simulator's
     `effective_at` as the injection time (start event),
  3. poll GET /alerts every 50 ms for a *detector* alert of the expected
     sensor and fault type detected at or after injection (end event),
  4. stop the fault and wait for recovery.

Latency = alert.detected_at - effective_at (both stamped by server clocks on
the same host). A trial with no alert within the timeout counts as MISSED.
The script never reads the simulator's fault flags to decide detection.

Link drop is measured twice:
  * link down -> first SILENT alert (the outage is noticed), and
  * link restored -> DELAYED alert (old readings arriving late are noticed).

Usage: python3 scripts/measure_detection.py [--url http://127.0.0.1:8080] [--trials 5]
"""

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

from bwclient import Api, docker_stats, environment, now_utc, parse_time

# Expected worst case per (fault, sensor), used only for the timeout.
TIMEOUT_S = {"silent": 15.0, "frozen": 30.0, "frozen:battery": 150.0, "delayed": 30.0}


def wait_for_alert(api: Api, sensor: str | None, fault_type: str, since_iso: str, timeout_s: float) -> dict[str, Any] | None:
    since = parse_time(since_iso)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for a in api.all_alerts():
            if a["fault_type"] == fault_type and (sensor is None or a["sensor_id"] == sensor):
                if parse_time(a["detected_at"]) >= since:
                    return a
        time.sleep(0.05)
    return None


def latency(alert: dict[str, Any] | None, start_iso: str) -> float | None:
    if alert is None:
        return None
    return round((parse_time(alert["detected_at"]) - parse_time(start_iso)).total_seconds(), 3)


def sensor_fault_trial(api: Api, fault: str, sensor: str) -> dict[str, Any]:
    api.wait_until_calm()
    started = api.fault("start", fault, sensor)["effective_at"]
    alert = wait_for_alert(api, sensor, fault, started, TIMEOUT_S.get(f"{fault}:{sensor}", TIMEOUT_S[fault]))
    stopped = api.fault("stop", fault, sensor)["effective_at"]
    recovered = None
    if alert:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            current = next((a for a in api.all_alerts() if a["id"] == alert["id"]), None)
            if current and current["resolved_at"]:
                recovered = round((parse_time(current["resolved_at"]) - parse_time(stopped)).total_seconds(), 3)
                break
            time.sleep(0.1)
    return {
        "fault": fault,
        "sensor": sensor,
        "injected_at": started,
        "alert_id": alert and alert["id"],
        "detected_at": alert and alert["detected_at"],
        "latency_s": latency(alert, started),
        "missed": alert is None,
        "stop_to_recovered_s": recovered,
    }


def link_drop_trial(api: Api, down_s: float) -> dict[str, Any]:
    api.wait_until_calm()
    started = api.fault("start", "link_drop")["effective_at"]
    silent = {s: wait_for_alert(api, s, "silent", started, TIMEOUT_S["silent"]) for s in ("motion", "gps", "battery")}
    remaining = down_s - (parse_time(now_utc().isoformat()) - parse_time(started)).total_seconds()
    if remaining > 0:
        time.sleep(remaining)
    restore = api.fault("stop", "link_drop")
    restored = restore["effective_at"]
    backlog = restore["status"]["link"]["backlog"]
    delayed = wait_for_alert(api, None, "delayed", restored, TIMEOUT_S["delayed"])
    api.wait_until_calm()
    sensors = {s["id"]: s["counters"] for s in api.get("/sensors")["sensors"]}
    return {
        "fault": "link_drop",
        "injected_at": started,
        "link_down_s": down_s,
        "silent_latency_s": {s: latency(a, started) for s, a in silent.items()},
        "silent_missed": [s for s, a in silent.items() if a is None],
        "restored_at": restored,
        "backlog_at_restore": backlog,
        "delayed_alert": delayed and {"sensor": delayed["sensor_id"], "detected_at": delayed["detected_at"]},
        "restore_to_delayed_alert_s": latency(delayed, restored),
        "missed": delayed is None,
        "counters_after": sensors,
    }


def summarise(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "median": round(statistics.median(values), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--battery-trials", type=int, default=3, help="battery freeze trials take ~1-2 min each")
    parser.add_argument("--link-down-s", type=float, default=10.0)
    parser.add_argument("--compose-project", default="boatwatch")
    parser.add_argument("--out", default="measurements")
    args = parser.parse_args()

    api = Api(args.url)
    api.fault("reset")
    report: dict[str, Any] = {"started_at": now_utc().isoformat(), "environment": environment(args.compose_project)}
    trials: list[dict[str, Any]] = []
    plan = [("silent", s, args.trials) for s in ("motion", "gps", "battery")]
    plan += [("frozen", "motion", args.trials), ("frozen", "gps", args.trials), ("frozen", "battery", args.battery_trials)]
    for fault, sensor, n in plan:
        for i in range(n):
            t = sensor_fault_trial(api, fault, sensor)
            trials.append(t)
            print(f"{fault:7} {sensor:8} trial {i + 1}/{n}: latency {t['latency_s']} s, recovered {t['stop_to_recovered_s']} s after stop")
    for i in range(args.trials):
        t = link_drop_trial(api, args.link_down_s)
        trials.append(t)
        print(f"link_drop trial {i + 1}/{args.trials}: silent {t['silent_latency_s']}, backlog {t['backlog_at_restore']}, delayed alert {t['restore_to_delayed_alert_s']} s after restore")
    api.fault("reset")

    summary: dict[str, Any] = {}
    for fault in ("silent", "frozen"):
        for sensor in ("motion", "gps", "battery"):
            rows = [t for t in trials if t["fault"] == fault and t.get("sensor") == sensor]
            summary[f"{fault}:{sensor}"] = {
                "latency_s": summarise([t["latency_s"] for t in rows if t["latency_s"] is not None]),
                "missed": sum(t["missed"] for t in rows),
                "trials": len(rows),
                "stop_to_recovered_s": summarise([t["stop_to_recovered_s"] for t in rows if t["stop_to_recovered_s"] is not None]),
            }
    links = [t for t in trials if t["fault"] == "link_drop"]
    summary["link_drop"] = {
        "trials": len(links),
        "first_silent_alert_s": summarise([min(v for v in t["silent_latency_s"].values() if v is not None) for t in links]),
        "restore_to_delayed_alert_s": summarise([t["restore_to_delayed_alert_s"] for t in links if t["restore_to_delayed_alert_s"] is not None]),
        "missed": sum(t["missed"] for t in links) + sum(len(t["silent_missed"]) for t in links),
        "backlog_readings": summarise([t["backlog_at_restore"] for t in links]),
    }
    report.update(finished_at=now_utc().isoformat(), summary=summary, trials=trials, docker_stats=docker_stats(args.compose_project))

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    path = out / f"detection-{report['started_at'][:19].replace(':', '')}.json"
    path.write_text(json.dumps(report, indent=2))
    print(json.dumps(summary, indent=2))
    print(f"raw results: {path}")


if __name__ == "__main__":
    main()
