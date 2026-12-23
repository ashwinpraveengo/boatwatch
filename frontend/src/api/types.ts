// Mirrors backend/app/schemas.py. One shape for REST and WebSocket.

export type Role = "viewer" | "operator";
export type SensorState = "unknown" | "healthy" | "silent" | "frozen" | "delayed";
export type CheckCondition = "active" | "clear" | "unknown";
export type FaultType = "silent" | "frozen" | "delayed";

export interface User {
  username: string;
  display_name: string;
  role: Role;
}

export interface LoginResponse {
  access_token: string;
  token_type: "bearer";
  expires_at: string;
  user: User;
}

export interface FieldInfo {
  name: string;
  label: string;
  unit: string;
  resolution: number;
}

export interface Reading {
  session_id: string;
  seq: number;
  recorded_at: string;
  received_at: string;
  transport_delay_s: number;
  values: Record<string, number>;
}

export interface Check {
  condition: CheckCondition;
  reason: string | null;
  details: Record<string, unknown>;
}

export interface Sensor {
  id: string;
  name: string;
  kind: string;
  description: string;
  expected_hz: number;
  fields: FieldInfo[];
  chart_fields: string[];
  state: SensorState;
  trusted: boolean;
  explanation: string;
  latest: Reading | null;
  age_s: number | null;
  last_received_at: string | null;
  since_last_arrival_s: number | null;
  last_on_time_at: string | null;
  checks: Record<FaultType, Check>;
  thresholds: {
    expected_period_s: number;
    silent_after_s: number;
    delayed_after_s: number;
    delay_clear_s: number;
    recovery_hold_s: number;
    frozen_rule: string;
  };
  counters: { readings: number; late: number; out_of_order: number; duplicates: number };
  history_rev: number;
  evaluated_at: string;
}

export interface Alert {
  id: number;
  sensor_id: string;
  sensor_name: string;
  fault_type: FaultType;
  severity: "warning" | "critical";
  message: string;
  details: Record<string, unknown>;
  detected_at: string;
  resolved_at: string | null;
  fault_active: boolean;
  acknowledged: boolean;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
}

export interface AlertsResponse {
  server_time: string;
  open: Alert[];
  past: Alert[];
  unacknowledged: number;
}

export interface HistoryPoint {
  t: string;
  values: Record<string, number | null>;
  count: number;
  late: boolean;
}

export interface HistoryResponse {
  sensor_id: string;
  start: string;
  end: string;
  bucket_s: number;
  fields: FieldInfo[];
  points: HistoryPoint[];
}

export interface SimulatorStatus {
  reachable: boolean;
  error?: string;
  session_id?: string;
  seed?: number;
  faults?: { silent: Record<string, string>; frozen: Record<string, string>; link_drop: string | null };
  link?: {
    connected: boolean;
    link_down: boolean;
    backlog: number;
    backlog_max: number;
    replay_rate_per_s: number;
    replayed: number;
    duplicates_resent: number;
    dropped_oldest: number;
  };
}

export interface StateMessage {
  type: "state";
  seq: number;
  server_time: string;
  vessel: { id: string; name: string };
  sensors: Sensor[];
  alerts: { version: number; open: Alert[]; unacknowledged: number };
  simulator: SimulatorStatus | null;
  clients: number;
}

export interface AuditEvent {
  id: number;
  occurred_at: string;
  username: string;
  role: string;
  action: string;
  target: string | null;
  outcome: "success" | "denied" | "rejected";
  details: Record<string, unknown>;
}

export interface FaultCommand {
  action: "start" | "stop" | "reset";
  fault?: "silent" | "frozen" | "link_drop";
  sensor?: string;
}

export interface FaultResult {
  ok: boolean;
  changed: boolean;
  message: string;
  effective_at: string;
}
