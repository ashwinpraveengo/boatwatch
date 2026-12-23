import type { Alert, Sensor } from "./api/types";

export function sensorFixture(overrides: Partial<Sensor> = {}): Sensor {
  return {
    id: "gps",
    name: "GPS",
    kind: "gps",
    description: "GNSS position fix",
    expected_hz: 1,
    fields: [
      { name: "lat", label: "Latitude", unit: "deg", resolution: 1e-6 },
      { name: "lon", label: "Longitude", unit: "deg", resolution: 1e-6 },
      { name: "sog_kn", label: "Speed over ground", unit: "kn", resolution: 0.01 },
      { name: "cog_deg", label: "Course over ground", unit: "deg", resolution: 0.1 },
      { name: "satellites", label: "Satellites", unit: "", resolution: 1 },
    ],
    chart_fields: ["sog_kn"],
    state: "healthy",
    trusted: true,
    explanation: "Live: newest reading 0.4 s old and arriving on time.",
    latest: {
      session_id: "s",
      seq: 10,
      recorded_at: "2026-12-23T10:00:10.000Z",
      received_at: "2026-12-23T10:00:10.050Z",
      transport_delay_s: 0.05,
      values: { lat: 13.051234, lon: 80.31, sog_kn: 4.1, cog_deg: 12.3, satellites: 11 },
    },
    age_s: 0.4,
    last_received_at: "2026-12-23T10:00:10.050Z",
    since_last_arrival_s: 0.35,
    last_on_time_at: "2026-12-23T10:00:10.050Z",
    checks: {
      silent: { condition: "clear", reason: null, details: {} },
      frozen: { condition: "clear", reason: null, details: {} },
      delayed: { condition: "clear", reason: null, details: {} },
    },
    thresholds: {
      expected_period_s: 1,
      silent_after_s: 3,
      delayed_after_s: 2,
      delay_clear_s: 3,
      recovery_hold_s: 3,
      frozen_rule: "lat, lon identical",
    },
    counters: { readings: 10, late: 0, out_of_order: 0, duplicates: 0 },
    history_rev: 0,
    evaluated_at: "2026-12-23T10:00:10.400Z",
    ...overrides,
  };
}

export function alertFixture(overrides: Partial<Alert> = {}): Alert {
  return {
    id: 7,
    sensor_id: "motion",
    sensor_name: "Motion",
    fault_type: "frozen",
    severity: "critical",
    message: "Motion values identical for 20 consecutive readings over 0.95 s.",
    details: {},
    detected_at: "2026-12-23T10:00:00Z",
    resolved_at: null,
    fault_active: true,
    acknowledged: false,
    acknowledged_at: null,
    acknowledged_by: null,
    ...overrides,
  };
}
