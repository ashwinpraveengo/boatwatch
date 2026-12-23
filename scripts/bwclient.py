"""Tiny standard-library client for the BoatWatch API, shared by the scripts.

No third-party packages: the measurement scripts run with any Python 3.10+.
"""

import json
import platform
import subprocess
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import Any


class Api:
    def __init__(self, base_url: str, username: str = "operator", password: str = "operator-demo") -> None:
        self.base = base_url.rstrip("/")
        self.token = self.post("/auth/login", {"username": username, "password": password}, auth=False)[
            "access_token"
        ]

    def _request(self, method: str, path: str, body: Any = None, auth: bool = True) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)  # noqa: S310 - local URL
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {exc.read()[:300]!r}") from exc

    def get(self, path: str) -> Any:
        return self._request("GET", path)

    def post(self, path: str, body: Any = None, auth: bool = True) -> Any:
        return self._request("POST", path, body, auth)

    def fault(self, action: str, fault: str | None = None, sensor: str | None = None) -> dict[str, Any]:
        body = {"action": action}
        if fault:
            body["fault"] = fault
        if sensor:
            body["sensor"] = sensor
        return self.post("/simulator/faults", body)

    def all_alerts(self) -> list[dict[str, Any]]:
        data = self.get("/alerts?limit=500")
        return data["open"] + data["past"]

    def wait_until_calm(self, timeout_s: float = 120) -> None:
        """Every sensor healthy and no open alert: a clean starting point."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            states = [s["state"] for s in self.get("/sensors")["sensors"]]
            if all(s == "healthy" for s in states) and not self.get("/alerts?limit=1")["open"]:
                return
            time.sleep(0.5)
        raise TimeoutError("system did not settle to all-healthy with no open alerts")


def parse_time(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def now_utc() -> datetime:
    return datetime.now(UTC)


def environment(compose_project: str) -> dict[str, Any]:
    """Describe the machine the numbers were measured on."""
    info: dict[str, Any] = {"os": platform.platform(), "python": platform.python_version()}
    try:
        with open("/proc/cpuinfo") as f:
            models = [line.split(":", 1)[1].strip() for line in f if line.startswith("model name")]
        info["cpu"] = models[0] if models else platform.processor()
        info["logical_cpus"] = len(models)
        with open("/proc/meminfo") as f:
            mem = {line.split(":")[0]: line.split(":")[1].strip() for line in f}
        info["mem_total"] = mem.get("MemTotal")
        info["mem_available_at_start"] = mem.get("MemAvailable")
    except OSError:
        info["cpu"] = platform.processor()
    info["docker"] = _run(["docker", "version", "--format", "{{.Server.Version}}"])
    info["docker_limits"] = "none set (containers may use all host CPUs and memory)"
    info["compose_project"] = compose_project
    return info


def docker_stats(compose_project: str) -> list[dict[str, str]]:
    out = _run(["docker", "stats", "--no-stream", "--format", "{{json .}}"])
    rows = [json.loads(line) for line in out.splitlines() if line.strip().startswith("{")]
    return [
        {"name": r["Name"], "cpu": r["CPUPerc"], "mem": r["MemUsage"]}
        for r in rows
        if r.get("Name", "").startswith(compose_project + "-")
    ]


def psql(compose_project: str, sql: str) -> str:
    return _run(
        ["docker", "compose", "-p", compose_project, "exec", "-T", "db",
         "psql", "-U", "boatwatch", "-d", "boatwatch", "-At", "-F", "|", "-c", sql]  # fmt: skip
    )


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False).stdout.strip()  # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {exc}"
