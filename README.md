# BoatWatch

A live console for one unmanned boat that tells an operator, at a glance,
whether each sensor's number can be trusted: **live**, **silent**, **frozen**
or **late**. It runs entirely on one machine with no internet. RSKD Labs
take-home task **FS-3**.

**Architecture:** a **simulator** (Python asyncio, fixed seed: GPS 1/s,
battery 1/s, motion 20/s) posts readings to an **API** (FastAPI) that stores
them in **PostgreSQL** with both `recorded_at` and `received_at`, judges each
sensor with rule-based checks, keeps alerts and an audit log, and streams
state over a WebSocket to a **React console** served from the same port.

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
| Sensor silent | motion **2.05**, GPS **2.87**, battery **2.87** | 0 of 15 | 0 |
| Value frozen | motion **1.02**, GPS **5.79**, battery **73.7** (range 70.0–80.8) | 0 of 13 | 0 |
| Burst of old readings | **0.12** after the link is restored and the backlog starts arriving (the drop itself: first silent alert after 1.92) | 0 of 5 | 0 |

* **Seconds until alert**: median from the simulator applying the fault to the
  alert's `detected_at`; 5 trials per sensor (3 for battery freeze). **Missed**:
  no alert within the timeout.
* **False alerts**: a real **600-second** run with no faults, 13,200 readings
  (exactly 1, 1 and 20 per second). The script rejects a run if a fault was
  active or the laptop suspended.
* **An honest poor result:** the first version silenced motion after 0.5 s.
  On a busy laptop it raised **8 false alerts in 10 minutes**, because the
  whole host sometimes stalls delivery for up to 1.6 s. The 2.0 s limit comes
  from 4.4 hours of measured gaps (none above 2.0 s). Those runs are kept in
  `measurements/before-fix/`.
* Scripts are in `scripts/`; the raw output is in `measurements/`.

* **Silent** fires at the sensor's limit (motion 2.0 s, 1 Hz sensors 3 s),
  counted from the arrival of its last *new* reading. **Frozen battery is slow
  on purpose**: SoC legitimately sits still ~38 s between 0.1 % steps, so the
  rule waits until the battery's own current adds up to two steps (720 A·s).

**Measured on:**

* 13th Gen Intel Core i5-1340P (16 threads), 16 GB RAM (≈4.9 GB free at start).
* Fedora 43 (Linux 7.3), Docker 29.9.3, no container limits.
* The stack used **144 MiB** RAM. CPU, as a share of one core: API 12 %,
  simulator 5 %, database 2 % (averages at 22 readings/s).
* One PostgreSQL row costs **~417 B** (265 B data + 150 B for three indexes; two runs: 416 and 418).
* One API process ingests about **10,500–11,000 readings/s**.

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
network. The console loads nothing from outside (bundled assets, system fonts,
CSP `default-src 'self'`). The browser tests fail on any non-local request;
`./scripts/offline_check.sh` runs the stack with `--pull never` on a Docker
network **with no route out** and passes all three faults and the viewer
refusal ([log](measurements/offline-check.log)); the **Wi-Fi-off run** is in
the video.

## Tests

```bash
docker compose -f compose.test.yaml run --rm --build backend-tests     # unit + integration (own throwaway PostgreSQL)
docker compose -f compose.test.yaml run --rm --build simulator-tests
docker compose -f compose.test.yaml down
cd frontend && npm ci && npm test                               # component/unit tests
./scripts/e2e.sh                                                # Playwright, isolated stack on :8091 (needs `npx playwright install chromium`)
```

## What still fails / limitations

* One boat, one API process; detector state is in memory (restored from the
  database on restart).
* A frozen battery at 0 A, or a frozen GPS reporting 0 kn, goes undetected.
* Clocks are assumed to agree within 2 s. Limits were tuned on one laptop; a
  host that stalls delivery for over 2 s (e.g. heavy swapping) raises motion
  silence.
* Tokens cannot be revoked before they expire (8 h); login has no rate limit;
  a database superuser could alter the audit log; plain HTTP (add TLS before
  serving on a LAN with `BOATWATCH_BIND=0.0.0.0`).

## AI use

Built with heavy use of an AI coding agent (Claude Code), which wrote most of
the code, tests and documentation from the task and my requirements. The
evidence in this README comes from the automated tests, the measurement
scripts and the permission-bypass tests described above. What I personally
reviewed, changed and verified is listed in the submission form.
