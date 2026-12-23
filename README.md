# BoatWatch

A live console for one unmanned boat that tells an operator, at a glance,
whether each sensor's number can be trusted: **live**, **silent**, **frozen**
or **late**. It runs entirely on one machine with no internet. RSKD Labs
take-home task **FS-3**.

**Architecture:** three containers.

* **simulator** (Python asyncio, fixed seed) produces GPS 1/s, battery 1/s and motion 20/s.
* **api** (FastAPI) stores every reading in **PostgreSQL** with both
  `recorded_at` and `received_at`, judges each sensor with rule-based checks,
  keeps alerts and an audit log, and streams state over a WebSocket.
* The **React console** is built into the API image and served from the same port.

Design notes: [docs/DESIGN.md](docs/DESIGN.md) · API: [docs/API.md](docs/API.md) · Scaling answers: [docs/SCALING.md](docs/SCALING.md)

## Run it

Prerequisites: Docker with Compose v2, and ~2 GB of disk. Internet is needed for the first build only.

```bash
git clone <this repository> boatwatch && cd boatwatch
docker compose up
```

Open **http://localhost:8080**. The first run builds the images (~2 minutes);
later runs start in seconds. The database is migrated and seeded with demo
data automatically. Stop with `Ctrl-C`; `docker compose down` keeps the data.

| Demo account (evaluation only) | Password | Can |
|---|---|---|
| `viewer` | `viewer-demo` | look |
| `operator` | `operator-demo` | look, acknowledge alerts, inject simulated faults, read the audit log |

These are demo defaults, overridable with `BOATWATCH_DEMO_*` (see `compose.yaml`).

**Try a fault:** sign in as `operator` and use **Simulator test controls**.

* **Make silent:** the sensor stops sending.
* **Make frozen:** it keeps sending the same values with fresh timestamps.
* **Drop radio link:** everything is buffered on the boat. **Restore link**
  replays the buffer live-first, so a burst of old readings arrives.

Watch the card turn red or amber, the alert appear, and acknowledge it.
Acknowledging does not clear the fault; the detector does. Bad input gets a
clear message; try `bash samples/bad-requests.sh` and `python3 samples/send_readings.py`.

## Example API call

```bash
TOKEN=$(curl -s localhost:8080/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"viewer","password":"viewer-demo"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s localhost:8080/sensors -H "Authorization: Bearer $TOKEN"        # value, age, state per sensor
curl -s -X POST localhost:8080/alerts/1/acknowledge -H "Authorization: Bearer $TOKEN"
# → 403 {"detail":"Operators only: your role 'viewer' is not allowed to acknowledge alerts. This attempt was logged.", ...}
```

Required endpoints: `GET /sensors`, `GET /alerts`, `POST /alerts/{id}/acknowledge`,
`POST /simulator/faults`, `WS /live`. Examples are in [docs/API.md](docs/API.md).

## Results

| FAULT | SECONDS UNTIL ALERT | MISSED | FALSE ALERTS IN 10 MIN |
|---|---|---|---|
| Sensor silent | motion **0.58**, GPS **2.91**, battery **2.93** | 0 of 15 | 0 |
| Value frozen | motion **1.08**, GPS **5.87**, battery **70.8** (range 47.9–81.8) | 0 of 13 | 0 |
| Burst of old readings | **0.17** after the backlog starts arriving (the link drop itself: silent alert after 0.57) | 0 of 5 | 0 |

How these were measured:

* **Seconds until alert** is the median time from the simulator applying the
  fault to the detector's alert `detected_at`. There were 5 trials per row and
  sensor, and 3 for the battery freeze.
* **Missed** means no alert within the timeout.
* **False alerts** come from a real **600-second** run with no faults: 0 silent,
  0 frozen, 0 delayed, over 13,202 readings (22.0/s).
* Scripts are in `scripts/`; the raw output is in `measurements/`.

Why the numbers differ:

* **Silent** fires at the sensor's limit: 0.5 s for motion, 3 s for 1 Hz
  sensors, counted from its last arrival.
* **Frozen battery is slow on purpose.** SoC legitimately sits still for
  ~38 s between 0.1 % steps, so the rule waits until the battery's own current
  says two steps' worth of charge (720 A·s) has flowed.

**Measured on:**

* 13th Gen Intel Core i5-1340P (16 threads), 16 GB RAM (≈4.6 GB free at start).
* Fedora 43 (Linux 7.3), Docker 29.9.3, no container limits.
* The stack used ~160 MiB RAM and under 5 % CPU at 22 readings/s.
* One PostgreSQL row costs **416 B** (265 B data + 150 B for three indexes).
* One API process ingests about **11,000 readings/s**.

## One decision and what it cost

**The detector never sees which fault was injected; it infers every fault
from the readings.** Each sensor gets its own physics: an IMU always jitters,
so 20 identical samples mean frozen. A GPS reporting speed cannot keep an
identical fix. A battery's state of charge must move once its own current adds
up to two SoC steps.

This makes the alerts honest, but it costs speed and coverage:

* A frozen battery takes ~1 minute to prove.
* A battery frozen at 0 A, or a GPS frozen while reporting 0 kn, cannot be told
  apart from a genuinely idle sensor at all.

## Offline

After the first build every image is local, so `docker compose up` needs no
network. The console loads nothing from outside: assets are bundled, it uses
system fonts, and a CSP of `default-src 'self'` enforces that.

Verified in three ways:

* The browser test suite fails on any non-local request or console error.
* `./scripts/offline_check.sh` runs the stack with `--pull never` on a Docker
  network **with no route out**. DNS and outbound TCP fail, yet all three
  faults are detected and recover, and the viewer is refused
  ([log](measurements/offline-check.log)).
* The **Wi-Fi-off run with the browser** is shown in the walkthrough video.

## Tests

```bash
docker compose -f compose.test.yaml run --rm --build backend-tests     # unit + integration (own throwaway PostgreSQL)
docker compose -f compose.test.yaml run --rm --build simulator-tests
docker compose -f compose.test.yaml down
cd frontend && npm ci && npm test                               # component/unit tests
./scripts/e2e.sh                                                # Playwright, isolated stack on :8091 (needs `npx playwright install chromium`)
```

## What still fails / limitations

* One boat and one API process. Detector state is in memory and restored from
  the database on restart.
* A frozen battery at 0 A, or a frozen GPS reporting 0 kn, goes undetected (see above).
* Sensor and server clocks are assumed to agree within 2 s; they share a host here.
* Tokens cannot be revoked before they expire (8 h), and login has no rate
  limit. The audit log is append-only for the application, but a database
  superuser could still alter it.
* Plain HTTP. Put TLS in front before serving it on a LAN (`BOATWATCH_BIND=0.0.0.0`).

## AI use

Built with heavy use of an AI coding agent (Claude Code), which wrote most of
the code, tests and documentation from the task and my requirements. The
evidence in this README comes from the automated tests, the measurement
scripts and the permission-bypass tests described above. What I personally
reviewed, changed and verified is listed in the submission form.
