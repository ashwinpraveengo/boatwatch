# BoatWatch API

Base URL: `http://localhost:8080` (same origin as the console). JSON in and out.
Interactive OpenAPI docs: `http://localhost:8080/docs`.

Every error has the same shape:

```json
{ "detail": "<human readable message>", "code": "<machine code>" }
```

Validation errors (HTTP 422) add `"errors": [{"field": "...", "message": "..."}]`.

| Status | When |
|---|---|
| 401 `not_authenticated` / `invalid_token` | no `Authorization: Bearer …`, or a bad/expired token |
| 403 `forbidden` | signed in, but the role is not allowed (viewer → operator-only action); the attempt is audited |
| 404 | unknown alert or sensor |
| 409 `already_acknowledged` | the alert was already acknowledged (response says by whom, when) |
| 422 `validation_error` | malformed JSON, unknown fields, bad values |
| 503 `simulator_unavailable` | fault command could not reach the simulator |

## Required endpoints

| Method & path | Who | Purpose |
|---|---|---|
| `GET /sensors` | viewer, operator | latest value, its age and its state for each sensor |
| `GET /alerts` | viewer, operator | open alerts (fault still active) and past alerts (recovered) |
| `POST /alerts/{id}/acknowledge` | **operator only** | record who acknowledged; does not clear the fault |
| `POST /simulator/faults` | **operator only** | start or stop a simulated fault, or reset all |
| `WS /live` | viewer, operator | stream of full state snapshots, 4 per second |

## Additional endpoints

| Method & path | Who | Purpose |
|---|---|---|
| `POST /auth/login` | anyone | exchange username/password for a token |
| `GET /auth/me` | signed in | current user and role |
| `GET /sensors/{id}/history?seconds=120&points=240` | viewer, operator | bucketed history by recorded time; gaps omitted; late buckets flagged |
| `GET /simulator/status` | viewer, operator | which simulated faults are active, uplink backlog |
| `GET /audit?limit=50` | operator only | append-only audit log |
| `GET /health` | anyone | liveness + database check (Docker healthcheck) |
| `POST /internal/ingest` | `X-Ingest-Token` | telemetry intake used by the simulator |

## Examples

These were captured from a running stack.

### Sign in

```bash
curl -s http://localhost:8080/auth/login -H 'Content-Type: application/json' \
     -d '{"username":"operator","password":"operator-demo"}'
```

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5…",
  "token_type": "bearer",
  "expires_at": "2026-12-23T19:33:05.792030Z",
  "user": { "username": "operator", "display_name": "Demo Operator", "role": "operator" }
}
```

Wrong password or unknown user (same answer for both):

```json
HTTP 401
{ "detail": "Invalid username or password.", "code": "invalid_credentials" }
```

### GET /sensors

```bash
TOKEN=$(curl -s http://localhost:8080/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"viewer","password":"viewer-demo"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s http://localhost:8080/sensors -H "Authorization: Bearer $TOKEN"
```

One of the three sensors (trimmed: `fields` lists units and resolutions):

```json
{
  "server_time": "2026-12-23T11:33:05.863625Z",
  "vessel": { "id": "USV-01", "name": "Kestrel" },
  "sensors": [
    {
      "id": "motion",
      "name": "Motion",
      "expected_hz": 20.0,
      "state": "healthy",
      "trusted": true,
      "explanation": "Live: newest reading 0.1 s old and arriving on time.",
      "latest": {
        "session_id": "f2e94c71-8a8c-4135-9704-480bafd3ef9b",
        "seq": 1924,
        "recorded_at": "2026-12-23T11:33:05.720043Z",
        "received_at": "2026-12-23T11:33:05.722236Z",
        "transport_delay_s": 0.002,
        "values": { "roll_deg": -4.61, "pitch_deg": -0.98, "yaw_rate_dps": -0.19,
                    "accel_x_ms2": 0.002, "accel_y_ms2": -0.295, "accel_z_ms2": 9.326 }
      },
      "age_s": 0.144,
      "last_received_at": "2026-12-23T11:33:05.722236Z",
      "since_last_arrival_s": 0.141,
      "last_on_time_at": "2026-12-23T11:33:05.722236Z",
      "checks": {
        "silent":  { "condition": "clear", "reason": null, "details": { "since_last_arrival_s": 0.141, "limit_s": 0.5 } },
        "frozen":  { "condition": "clear", "reason": null, "details": { "repeat_count": 1, "repeat_span_s": 0.0 } },
        "delayed": { "condition": "clear", "reason": null, "details": {} }
      },
      "thresholds": {
        "expected_period_s": 0.05, "silent_after_s": 0.5, "delayed_after_s": 1.0,
        "delay_clear_s": 1.0, "recovery_hold_s": 1.0,
        "frozen_rule": "roll_deg, pitch_deg, yaw_rate_dps, accel_x_ms2, accel_y_ms2, accel_z_ms2 identical for >= 20 readings spanning >= 0.95 s"
      },
      "counters": { "readings": 1914, "late": 0, "out_of_order": 0, "duplicates": 0 },
      "history_rev": 0
    }
  ]
}
```

`state` is one of `unknown`, `healthy`, `silent`, `frozen`, `delayed`;
`trusted` is true only for `healthy`. `latest` is the newest reading by
`recorded_at` (the last *known* value, shown even when it is not live).

### POST /simulator/faults

```bash
curl -s http://localhost:8080/simulator/faults -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -d '{"action":"start","fault":"frozen","sensor":"motion"}'
```

Bodies: `{"action":"start"|"stop","fault":"silent"|"frozen","sensor":"gps"|"battery"|"motion"}`,
`{"action":"start"|"stop","fault":"link_drop"}` (whole link; no `sensor`), or `{"action":"reset"}`.

Bad input is refused with the reason:

```json
HTTP 422
{ "detail": "Invalid request - body: 'silent' needs a 'sensor' (one of: gps, battery, motion)",
  "code": "validation_error", "errors": [ { "field": "body", "message": "'silent' needs a 'sensor' (one of: gps, battery, motion)" } ] }
```

### POST /alerts/{id}/acknowledge

As a viewer (the console disables the button, but the API is what refuses):

```json
HTTP 403
{ "detail": "Operators only: your role 'viewer' is not allowed to acknowledge alerts. This attempt was logged.",
  "code": "forbidden", "required_role": "operator", "your_role": "viewer" }
```

As an operator: `200` with the updated alert and
`"message": "Acknowledged. The fault is still active; the alert closes when the sensor recovers."`.
A second acknowledgement gets `409 already_acknowledged`.

### WS /live

```js
const ws = new WebSocket("ws://localhost:8080/live");
ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token }));
ws.onmessage = (e) => console.log(JSON.parse(e.data));
```

1. `{"type":"hello","user":{…},"broadcast_interval_s":0.25,"token_expires_at":"…"}`
2. then every 250 ms `{"type":"state","seq":…,"server_time":…,"sensors":[…same as GET /sensors…],"alerts":{"version":…,"open":[…],"unacknowledged":…},"simulator":{…},"clients":…}`

Every state message is a complete snapshot, so a client that reconnects is
fully resynchronised by the next message. When `alerts.version` changes, the
console re-fetches `GET /alerts` for the history list. Close codes: `4401`
(not authenticated / token expired), `1013` (too many clients), `1008`
(client too slow).

### POST /internal/ingest (simulator → API)

```bash
curl -s http://localhost:8080/internal/ingest -H 'X-Ingest-Token: demo-ingest-token' \
     -H 'Content-Type: application/json' --data @samples/ingest-mixed.json
```

Each reading is validated on its own: good ones are stored, bad ones are
listed with the reason, and duplicates (same sensor, session and seq) are
counted and ignored. See [`samples/`](../samples) for valid and invalid inputs.
