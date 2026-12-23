# BoatWatch design notes

This document explains how BoatWatch decides whether a number can be trusted,
and why each limit is what it is. The README is the short version.

## 1. Architecture

```mermaid
flowchart LR
  subgraph sim["simulator container"]
    M["seeded sensor models<br/>GPS 1 Hz · battery 1 Hz · motion 20 Hz"] --> F["fault layer<br/>silent / frozen"] --> U["uplink<br/>bounded store-and-forward"]
    C["control API :9000<br/>(internal only)"]
  end
  subgraph api["api container :8000 → host 127.0.0.1:8080"]
    I["POST /internal/ingest"] --> DB1[("PostgreSQL")]
    I --> D["detector<br/>(in memory)"]
    W["watchdog every 100 ms"] --> D --> A["alert manager"] --> DB1
    B["broadcast every 250 ms"] --> WS["WS /live"]
    R["REST: /sensors /alerts /simulator/faults …"]
    S["built React console (static)"]
  end
  U -- "HTTP batches every 100 ms<br/>X-Ingest-Token" --> I
  R -- "operator fault command<br/>X-Control-Token" --> C
  WS --> UI["browser console"]
  R --> UI
  S --> UI
```

* **Three containers** (`compose.yaml`): `db` (PostgreSQL 16, not published),
  `api` (FastAPI; also serves the built console, so the browser talks to one
  origin and needs no CORS), `simulator` (asyncio). One `docker compose up`.
* **The detector never sees fault flags.** Faults are applied inside the
  simulator to what it sends. The API forwards an operator's fault command to
  the simulator, but `app/detection/` imports nothing from the simulator
  client; every verdict is inferred from stored readings and the clock.
* **Single API process by design.** Detector state is in memory (bounded: a
  few timestamps and counters per sensor), which keeps it simple and fast for
  one boat. Scaling is discussed in [SCALING.md](SCALING.md).

### One reading, end to end

1. The simulator's motion task wakes on a monotonic schedule (`t0 + n·50 ms`),
   takes sample `n` from the seeded model, stamps `recorded_at` (UTC), and
   queues `{sensor_id, seq, recorded_at, payload}`.
2. Every 100 ms the uplink POSTs queued readings to `/internal/ingest`.
3. The API stamps `received_at` from its own clock, validates each reading
   (sensor known, fields present, finite, in range, timestamp policy), and
   inserts the batch with `ON CONFLICT (sensor_id, session_id, seq) DO NOTHING`.
4. Only rows actually inserted are fed to the detector (`observe()`), in
   measurement order per sensor.
5. Every 100 ms the watchdog assesses every sensor and opens/resolves alerts.
6. Every 250 ms a full state snapshot is pushed to every WebSocket client;
   the console renders it (4 updates/s even though 22 readings/s arrive).

## 2. Timestamps: which clock answers which question

| Quantity | Definition | Clock | Used for |
|---|---|---|---|
| `recorded_at` | when the sensor measured the value | sensor (simulator) | chart x-axis, ordering, "newest value", freeze rules |
| `received_at` | when the API accepted the reading | server | silence, "last arrival" |
| reading age | `now − recorded_at` of the newest value | server | "Reading age" on each card; staleness |
| transport delay | `received_at − recorded_at` | both | late-data detection, "Transport delay" on each card |
| time since last arrival | `now − last received_at` | server | silence detection, "Last arrival" |

Rules that follow from this:

* **The newest value is the one with the latest `recorded_at`**, never the
  last one to arrive. Ties are broken by insertion order (`id`), the same
  ordering as the `(sensor_id, recorded_at DESC, id DESC)` index. An old
  reading that arrives after a newer one is stored as history, counted as
  out-of-order, and never replaces the displayed value.
* **Age always comes from `recorded_at`**, so a reading recorded 40 s ago that
  arrived 1 ms ago is shown as 40 s old.
* **Charts are placed by `recorded_at`**; backfilled points (arrived late)
  are drawn as amber dots, and missing periods are left as gaps.
* All timestamps are `timestamptz`, handled in UTC; the console shows UTC.
* **Clock assumptions.** The simulator and API run on the same host, so they
  share a clock. On a real boat the sensor gateway would need GPS/NTP time;
  see SCALING.md question 5. Readings stamped more than **2 s in the
  future** are rejected with a reason (not clamped to "now", which would make
  a broken clock look fresh). Readings older than the **24 h** retention
  window are rejected. Naive (zone-less) timestamps are rejected.
* **Simulator restarts.** Each simulator process has a new `session_id`
  (UUID), and `seq` restarts at 0. Reading identity is
  `(sensor_id, session_id, seq)`, so a restart never collides with old rows,
  while a retransmission within a session is recognised as a duplicate.

## 3. Detection rules

One rule per fault type, parameterised per sensor
([`backend/app/sensors.py`](../backend/app/sensors.py) is the single place
where the numbers live; `GET /sensors` reports them too).

| | GPS (1 Hz) | Battery (1 Hz) | Motion (20 Hz) |
|---|---|---|---|
| **Silent** when no new reading has arrived for | 3.0 s (3 periods) | 3.0 s | 2.0 s (40 periods) |
| **Late** reading when `received_at − recorded_at` > | 2.0 s | 2.0 s | 2.0 s |
| **Delayed** clears after no late arrival for | 3.0 s | 3.0 s | 1.0 s |
| **Frozen** when | lat/lon bit-identical for ≥ 6 fixes spanning ≥ 5 s **while** reporting ≥ 0.5 kn | SoC unchanged while the battery's own current adds up to ≥ 2 SoC steps of charge (720 A·s) **and** ≥ 30 s | all 6 axes bit-identical for ≥ 20 samples (0.95 s) |
| Alert closes after the fault is clear for | 3.0 s | 3.0 s | 1.0 s |

### Why these numbers

* **Silence** is measured on the server clock (`received_at`), so it works
  even if the sensor clock is wrong, and only counts readings that became the
  live value: a backlog of old readings proves the link works, not that the
  sensor is alive. The watchdog evaluates every 100 ms, so silence is detected
  even when no message arrives at all. 1 Hz sensors get 3 s: two missed
  readings are tolerated, three are not.
* **Motion's limits come from the link, not from its 20 Hz rate.** Readings
  travel in 100 ms batches. On a busy laptop (Docker builds and tests next to
  the stack) the whole host occasionally stalls delivery with no sample lost:
  over 4.4 h and ~240,000 motion arrivals there were 10 gaps over 1.0 s, 2 over
  1.5 s (max 1.57 s, seen at the same second on two independent stacks) and
  none over 2.0 s. The original 0.5 s silence / 1.0 s late limits gave 8 false
  alerts in a 10-minute run under load, and a first fix of 1.5 s still gave 1
  (`measurements/before-fix/`). Motion now uses 2.0 s (40 periods) and the
  same 2 s late limit as the other sensors. Cost: motion silence is reported
  ~1.5 s later than before.
* **Late data** thresholds sit above the worst delivery delay we measured
  under load (1.6 s) and well below a link outage.
* **Freeze rules compare raw stored values**, never display-rounded ones.
  The console shows values at the sensor's own resolution, so it never hides a
  change the detector can see.

### Why a steady battery is fine but a steady motion sensor is not

* A **MEMS motion sensor always has noise**. Its six axes at 0.01°/0.001 m/s²
  resolution have noise several steps wide, so two identical consecutive
  samples are already unlikely, and 20 in a row (1 s) do not happen to a
  working unit, whether the boat is moving or tied up. Repetition alone is
  the fault.
* A **battery's state of charge is supposed to be steady**: it is reported in
  0.1 % steps, and at the simulator's ~9.5 A draw on a 100 Ah pack one step
  takes ~38 s. With no load it may not move for hours. So "unchanged" proves
  nothing. The rule asks a physical question instead: *has the battery itself
  reported enough current to move SoC by two steps?* Two steps (720 A·s, ~75 s
  at 9.6 A) gives a 2× margin over the worst legitimate wait of one step. An
  idle battery (0 A) is never flagged.
* **GPS sits in between.** A receiver may legitimately hold a fixed position
  when stationary (many have a "static hold" filter), so an unchanged fix is
  only suspicious while the same receiver reports speed over ground ≥ 0.5 kn.
  At 0.5 kn the boat moves ≥ 1.3 m in 5 s, about 11 steps of the 1e-6°
  resolution. *Simulator assumption:* the simulated boat is always under way
  (~4 kn patrol circle), so normal operation never meets the exemption.

### States and precedence

Each check returns `active`, `clear` or `unknown` (not enough evidence).
A sensor's state is the most severe active check:
**SILENT > FROZEN > DELAYED > HEALTHY**, and `UNKNOWN` before the first
reading or during the 10 s startup grace after an API restart. Every check
is still reported, and alerted, separately (e.g. a frozen sensor that then
goes silent shows SILENT, and the FROZEN alert stays open because no new data
has proved it unfrozen).

```mermaid
stateDiagram-v2
  [*] --> UNKNOWN
  UNKNOWN --> HEALTHY: readings arrive, no check active
  UNKNOWN --> SILENT: grace over, nothing arrived
  HEALTHY --> SILENT: no arrival > silent limit
  HEALTHY --> FROZEN: value stuck (sensor-specific rule)
  HEALTHY --> DELAYED: late readings arriving
  SILENT --> HEALTHY: reading arrives
  FROZEN --> HEALTHY: value changes
  DELAYED --> HEALTHY: late arrivals stop and an on-time reading arrives
```

### Startup and restarts

* Fresh start: sensors are `UNKNOWN` until their first reading; if nothing
  arrives within the 10 s grace they become `SILENT` ("no reading since the
  console started").
* API restart: the newest stored reading per sensor is restored (one index
  probe per sensor), open alerts are reloaded, and silence is not judged
  during the grace period. Freeze trackers start empty and need fresh evidence.

## 4. Alerts

* One alert = one incident of one fault type on one sensor. While it is open
  the same fault cannot open a second alert (in memory, and enforced by the
  partial unique index `uq_alert_one_open`).
* **Recovery needs positive evidence**: the check must be `clear` (not
  `unknown`) for the sensor's recovery hold (1–3 s) before the alert closes;
  `resolved_at` records when the fault actually cleared. If the fault returns
  within the hold, the same incident continues; after it closes, a recurrence
  is a new alert.
* **Acknowledged ≠ fixed.** Acknowledging records who saw it and when; only
  the detector closes an alert. The console shows "Fault active / Recovered"
  and "Not acknowledged / Ack: who, when" as separate facts.
* Acknowledgement is a single conditional `UPDATE … WHERE acknowledged_at IS
  NULL RETURNING …` plus an audit row, in one transaction. Ten simultaneous
  clicks give exactly one 200 and nine 409s (tested).
* Severity: silent and frozen are **critical** (no data, or data that lies);
  delayed is a **warning** (the data is real, only late, and never shown as live).

## 5. Link drop and the burst of old readings

* During `link_drop` every sensor keeps sampling; the uplink keeps readings
  in a **bounded** buffer (50,000 readings ≈ 38 min) with their original
  `recorded_at`. If it fills, the oldest are dropped and counted.
* On reconnection the uplink sends **live readings first** every 100 ms, and
  replays the backlog oldest-first in bounded chunks (200 readings/s, ~9×
  real time), so the console shows live values immediately while history
  backfills.
* The batch sent just before the drop is **sent again**, as a radio would
  after a lost acknowledgement; the database drops these duplicates.
* The API sees: arrivals stop → **SILENT** for all three sensors; arrivals
  resume (live, on time) → SILENT clears; late readings arrive → **DELAYED**
  alert ("N readings arrived late, up to X s after they were recorded"),
  stored as history, counted as out-of-order, never shown as live → once
  late arrivals stop and on-time ones continue, DELAYED clears.
* An unreachable API is handled the same way (the uplink buffers and retries
  every second), so restarting the API loses no readings.

Faults on one sensor (`silent`, `frozen`) and the whole-link `link_drop` can
be combined. If a sensor is both silent and frozen, silent wins (nothing is sent).

## 6. Security

* **Two roles** in `users.role`: `viewer` (read) and `operator` (read,
  acknowledge, fault commands, audit log). Passwords hashed with Argon2id.
* **Bearer tokens** (JWT, HS256, 8 h): the signing key comes from
  `BOATWATCH_JWT_SECRET` or is generated on first start and stored in the
  database, so no signing key is in the repository. Only HS256 is accepted
  (an `alg: none` token is refused, tested). The token carries only the user
  id; **the role is re-read from the database on every request**.
* **Authorization is enforced in the API** (`app/deps.py: require_operator`).
  A viewer calling `POST /alerts/{id}/acknowledge` directly gets **403** with
  a clear message, and the attempt is written to the audit log. Unauthenticated
  calls get **401** with `WWW-Authenticate: Bearer`.
* **WebSocket auth**: the client sends `{"type":"auth","token":…}` as its
  first message (the token never appears in a URL or access log); otherwise
  the socket is closed with code 4401 after 5 s. The stream closes when the
  token expires.
* **Audit log** (`audit_events`) records acknowledgements, fault commands and
  refused attempts with user, role, time and target. A database trigger
  rejects `UPDATE`, `DELETE` and `TRUNCATE`, so the application cannot edit
  history (a database superuser still can; that is a documented limit).
* **Token storage** in the browser: `sessionStorage` (survives reload, gone
  when the tab closes). XSS is the main risk to that choice; it is mitigated by
  React's escaping (no raw HTML anywhere) and a strict Content-Security-Policy
  (`script-src 'self'`). Bearer tokens are not sent automatically by the
  browser, so there is no CSRF exposure.
* **Network exposure**: only the API port is published, on `127.0.0.1` by
  default (`BOATWATCH_BIND=0.0.0.0` to serve a LAN). PostgreSQL and the
  simulator control API are reachable only inside the Docker network, and
  both internal APIs also require shared tokens.
* **Demo secrets** (`viewer-demo`, `operator-demo`, the ingest and control
  tokens, the DB password) are defaults for evaluation, overridable by
  environment variables. They are not production credentials.

## 7. Offline operation

* All JavaScript, CSS and the chart library are bundled by Vite into the API
  image; fonts are the operating system's (`system-ui`, `ui-monospace`);
  icons are inline SVG components. The CSP (`default-src 'self'`) makes the
  browser refuse anything from another origin, so an accidental external
  reference would fail loudly instead of silently needing the internet.
* After `docker compose build` (or the first `docker compose up`), every image
  is local. `docker compose up` without `--build` needs no network.
* The console's link indicator is about the **local server link** (the
  WebSocket), not the internet: an air-gapped console with a healthy local
  link is fully "live".

## 8. Storage and retention

* One reading is one row with a JSONB payload. Measured cost (heap + 3
  indexes) is in the README and `measurements/`.
* Indexes: the primary key, the `(sensor_id, session_id, seq)` uniqueness
  constraint (needed for idempotent replay), and `(sensor_id, recorded_at
  DESC, id DESC)` for the newest reading and history windows.
* A retention task deletes readings older than `BOATWATCH_RETENTION_HOURS`
  (default 24 h) every 10 minutes, in bounded batches per sensor. At 22
  readings/s, 24 h is about 1.9 million rows. Alerts and the audit log are kept.

## 9. Known limitations

* One boat, one API process; detector state is in memory (restored from the
  database on restart).
* A frozen battery at 0 A, or a frozen GPS that reports 0 kn, cannot be told
  apart from a legitimately idle sensor by its own data; that would need
  cross-sensor correlation (e.g. motion shows the boat is moving).
* Clock skew between sensor and server is assumed small (same host here).
* No server-side session revocation: logout discards the token in the
  browser; a stolen token is valid until it expires (8 h).
* No rate limiting on login.
