"""Runs INSIDE the api container on an internal (no-internet) Docker network.

Standard library only, fed to `python -` by scripts/offline_check.sh.
1. Proves there is no route to the internet (DNS and a raw TCP connect fail).
2. Exercises the whole product over the local network: login, all sensors
   live, each of the three faults detected and recovered, viewer refused.
Prints PASS/FAIL per step and exits non-zero on any failure.
"""

import json
import socket
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
failures = 0


def step(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  - ' + detail) if detail else ''}", flush=True)


def call(method: str, path: str, token: str | None = None, body: object = None) -> tuple[int, dict]:
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode())
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait(predicate, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.25)
    return False


# 1. No internet ------------------------------------------------------------
try:
    socket.getaddrinfo("example.com", 443)
    step("no DNS resolution of example.com", False, "it resolved")
except OSError as e:
    step("no DNS resolution of example.com", True, type(e).__name__)
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3).close()
    step("no TCP route to 1.1.1.1:443", False, "connected")
except OSError as e:
    step("no TCP route to 1.1.1.1:443", True, type(e).__name__)

# 2. The product, offline ------------------------------------------------------
status, body = call("POST", "/auth/login", body={"username": "operator", "password": "operator-demo"})
op = body.get("access_token")
step("operator login", status == 200)
status, body = call("POST", "/auth/login", body={"username": "viewer", "password": "viewer-demo"})
viewer = body.get("access_token")
step("viewer login", status == 200)


def states() -> dict[str, str]:
    return {s["id"]: s["state"] for s in call("GET", "/sensors", op)[1]["sensors"]}


def open_alerts() -> list[tuple[str, str]]:
    return [(a["sensor_id"], a["fault_type"]) for a in call("GET", "/alerts", op)[1]["open"]]


call("POST", "/simulator/faults", op, {"action": "reset"})
step("all sensors live", wait(lambda: set(states().values()) == {"healthy"} and not open_alerts(), 60), str(states()))

for fault, sensor in [("silent", "gps"), ("frozen", "motion")]:
    call("POST", "/simulator/faults", op, {"action": "start", "fault": fault, "sensor": sensor})
    t0 = time.monotonic()
    ok = wait(lambda s=sensor, f=fault: (s, f) in open_alerts(), 20)
    step(f"{fault} {sensor} detected", ok, f"{time.monotonic() - t0:.1f} s, state={states()[sensor]}")
    call("POST", "/simulator/faults", op, {"action": "stop", "fault": fault, "sensor": sensor})
    step(f"{fault} {sensor} recovered", wait(lambda: not open_alerts() and set(states().values()) == {"healthy"}, 30))

call("POST", "/simulator/faults", op, {"action": "start", "fault": "link_drop"})
step("link drop: all silent", wait(lambda: set(states().values()) == {"silent"}, 15), str(states()))
time.sleep(5)
call("POST", "/simulator/faults", op, {"action": "stop", "fault": "link_drop"})
step("burst of old readings detected (delayed)", wait(lambda: any(f == "delayed" for _, f in open_alerts()), 15))
step("recovered to all live", wait(lambda: not open_alerts() and set(states().values()) == {"healthy"}, 60), str(states()))

alert_id = call("GET", "/alerts", op)[1]["past"][0]["id"]
status, body = call("POST", f"/alerts/{alert_id}/acknowledge", viewer)
step("viewer acknowledge refused with 403", status == 403, body.get("detail", ""))
status, _ = call("POST", f"/alerts/{alert_id}/acknowledge", op)
step("operator acknowledge accepted", status == 200)

print("OFFLINE CHECK:", "ALL PASSED" if failures == 0 else f"{failures} FAILED", flush=True)
sys.exit(1 if failures else 0)
