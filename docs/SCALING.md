# Scaling questions

Each answer is under 200 words. The inputs are our own measurements
(`measurements/`, on an i5-1340P laptop):

* **416 B per stored reading**: 265 B row + 150 B for three indexes, JSONB payload.
* **~11,000 readings/s**: the ceiling of one API process with batched multi-row INSERTs.
* **6.2 KB per WebSocket snapshot**, sent 4 times a second.
* **~160 MiB RAM** for all three containers.
* **Silence limits**: 2.0 s for motion, 3 s for GPS and battery.

## 1. Two hundred boats

200 × 50 × 1/s = **10,000 messages/s**; × 86,400 = **864 million rows/day**.
At our measured 416 B/row that is 864 M × 416 B = **359 GB/day (335 GiB)**,
plus about as much again in WAL, and doubled by a replica. Our single API
process tops out at ~11,000 readings/s, so there is no headroom.

What I would change:
* **Batch at the edge**: each boat gateway sends one batch per second, and the
  ingest service writes with `COPY` into a staging table, then
  `INSERT … ON CONFLICT DO NOTHING`.
* **Narrow typed rows instead of JSONB**: sensor id as smallint, one value
  column, no surrogate id. I estimate (not measured) ~80 B/row, about 69 GB/day.
* **Daily time partitions** with BRIN indexes on time, so retention becomes
  `DROP PARTITION` instead of DELETE and vacuum.
* **Several stateless ingest workers** behind a queue; detection sharded by boat.

**Retention**: raw readings for 7 days (~0.5 TB as narrow rows). 1-minute aggregates
(min/max/avg/last) for 90 days, hourly aggregates for years. Alerts and audit
are kept forever. The cost: older history loses detail, and forensic replays
beyond 7 days need the aggregates.

## 2. One screen, 200 boats

The page should show a **fleet grid**: one tile per boat, sorted
worst-first. Each tile shows the worst sensor state, how many sensors are
untrusted, the oldest reading age, unacknowledged alerts, and when the last
contact was. Filters cover "not trusted", "unacknowledged" and the mast/region.
Clicking a tile opens today's single-boat console, subscribed to that boat only.

The browser should **not receive raw readings** (10,000/s) or per-sensor
snapshots. Our snapshot is 6.2 KB for one boat of 3 sensors. Scaled to
200 boats × 50 sensors it would be ~20 MB per message, impossible at 4 Hz.
Instead the server sends ~150 B per boat and only when a boat's summary
changes. Worst case is 200 × 150 B = 30 KB/s; typically a few KB/s.
Unchanged boats cost nothing.

**Redraw** tiles at most once per second and batch the changes into one
render. Ages tick locally from the last update, like today's console. Alerts
for a newly untrusted boat are pushed immediately and sorted to the top. The
detail view keeps 4 Hz. The cost is that the fleet view lags up to 1 s and
hides per-sensor detail until you drill in.

## 3. The alert storm

**Today's build:** each sensor alerts on its own. Run 60 times (it serves one
boat), it would raise **60 × 50 = 3,000 SILENT alerts** within about 3 s:
3,000 rows and 3,000 acknowledgements, and the cause, a mast, appears nowhere.

**Redesign:**
1. **Per boat**: when most of a boat's sensors go silent within a few seconds,
   raise one "Boat link lost" incident and attach the sensor alerts as children.
2. **Per shared infrastructure**: a topology table maps boat → mast. When
   ≥ N boats on the same mast go silent within 10 s, open one
   **"Mast M3: 60 of 60 boats silent since 14:02:05"** incident. It names the
   suspected cause, lists the affected boats, and needs one acknowledgement.
3. **Do not hide unrelated failures.** Grouping only absorbs *silence* on
   boats behind that mast. A frozen sensor, a boat on another mast, or a boat
   still silent after the mast recovers alerts separately.
4. When the mast recovers, close the incident. Boats that did not come back
   become individual alerts.

The cost is a topology table to maintain, and a short correlation window that
delays the first alert by a few seconds.

## 4. Everyone comes back

**Assumption:** 50 sensors at 1 Hz, so 60 × 50 × 7,200 =
**21.6 million backlog readings** (~9 GB at 416 B/row) arrive while live
traffic is 10,000/s.

**Live stays live:** live and backfill take separate paths with separate
priorities, as our simulator already does at small scale (live first, backlog
capped at 200 readings/s). The server runs live ingestion on its own workers.
Backfill goes to a **bounded queue**. When that queue is full, backfill gets
`429 Retry-After` and boats keep the data in their bounded buffers. Since
"latest value" is decided by `recorded_at`, old readings never replace live
values, and each sensor's DELAYED alert is grouped into one
"backfill in progress" notice per mast.

**Rate:** if backfill gets ~10,000 rows/s through `COPY` batches (our single
process manages ~11,000/s), 21.6 M rows take **~36 minutes**. Buying faster
backfill costs more workers and more database I/O.

**Duplicates:** reading identity `(boat, sensor, session, seq)` with
`ON CONFLICT DO NOTHING`, as built, makes resends harmless. Boats also track
the highest acknowledged `seq` per stream, so they only resend what is
unacknowledged. Out-of-order rows are inserted into their time partition and
charts are re-fetched, which is how `history_rev` works today.

## 5. Air-gapped for a year

* **Clocks**: a GPS-disciplined NTP server (chrony with PPS) on site; boats
  sync to GPS time. Alarm on any offset over 0.5 s.
* **Passwords**: per-person accounts, rotation every 90 days through an admin
  CLI, and rotation of the database and ingest secrets.
* **Patches**: monthly signed bundles (`docker save` images plus SBOM,
  signature verified offline) carried in on scanned media and staged on a
  test box first.
* **Disk**: partition-drop retention, disk alarms at 70 % and 85 %, Docker log
  rotation.
* **Logs out**: an export script writes redacted logs, metrics and audit to an
  encrypted, checksummed USB stick.

**Most teams forget clock drift.** Without the internet there is no NTP, and
a typical real-time clock drifts 1–4 s per day. Our whole trust model
compares sensor time with server time. Within days of drift every reading
looks **late** (false DELAYED alerts), or is **rejected as from the future**
(our 2 s skew limit). Ages become meaningless, and a "live" badge either cries
wolf or vanishes. Nothing crashes, so nobody notices until the data is
already untrustworthy.
