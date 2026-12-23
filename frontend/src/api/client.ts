// Thin fetch wrapper: same-origin requests, bearer token, uniform errors.

import type { AlertsResponse, AuditEvent, FaultCommand, FaultResult, HistoryResponse, LoginResponse, User } from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler = () => {};

/** Called when the server says the session is no longer valid (HTTP 401). */
export function setUnauthorizedHandler(handler: UnauthorizedHandler): void {
  onUnauthorized = handler;
}

async function request<T>(path: string, token: string | null, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body !== undefined) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the BoatWatch server on this network.");
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail =
      body && typeof body === "object" && "detail" in body && typeof body.detail === "string"
        ? body.detail
        : `Request failed (HTTP ${response.status})`;
    const code = body && typeof body === "object" && "code" in body && typeof body.code === "string" ? body.code : "error";
    if (response.status === 401 && token) onUnauthorized();
    throw new ApiError(response.status, code, detail);
  }
  return body as T;
}

export const api = {
  login: (username: string, password: string) =>
    request<LoginResponse>("/auth/login", null, { method: "POST", body: JSON.stringify({ username, password }) }),
  me: (token: string) => request<User>("/auth/me", token),
  alerts: (token: string) => request<AlertsResponse>("/alerts?limit=100", token),
  acknowledge: (token: string, id: number) =>
    request<{ message: string }>(`/alerts/${id}/acknowledge`, token, { method: "POST" }),
  history: (token: string, sensorId: string, seconds: number, points: number) =>
    request<HistoryResponse>(`/sensors/${encodeURIComponent(sensorId)}/history?seconds=${seconds}&points=${points}`, token),
  fault: (token: string, command: FaultCommand) =>
    request<FaultResult>("/simulator/faults", token, { method: "POST", body: JSON.stringify(command) }),
  audit: (token: string) => request<{ events: AuditEvent[] }>("/audit?limit=25", token),
};
