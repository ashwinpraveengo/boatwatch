"""Client for the simulator's internal control API.

The API forwards authorised fault commands to the simulator and polls its
status for display. Nothing in app/detection imports this module: the
detector never learns which fault was injected.
"""

from typing import Any

import httpx


class SimulatorUnavailable(Exception):
    pass


class SimulatorRejected(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class SimulatorClient:
    def __init__(self, base_url: str, control_token: str, timeout_s: float = 2.0) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url, timeout=timeout_s, headers={"X-Control-Token": control_token}
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, json: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = await self._client.request(method, path, json=json)
        except httpx.HTTPError as exc:
            raise SimulatorUnavailable(f"simulator unreachable: {type(exc).__name__}") from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise SimulatorUnavailable(f"simulator returned non-JSON (HTTP {response.status_code})") from exc
        if response.status_code >= 400:
            raise SimulatorRejected(response.status_code, str(body.get("detail", "rejected")))
        return dict(body)

    async def command(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/faults", json=payload)

    async def status(self) -> dict[str, Any]:
        return await self._request("GET", "/status")
