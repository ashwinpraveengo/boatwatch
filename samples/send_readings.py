#!/usr/bin/env python3
"""Send hand-made readings to a running BoatWatch and print what it says.

Shows how the API treats good and bad input. Timestamps are generated
relative to now, so this works whenever you run it. Standard library only.

    python3 samples/send_readings.py              # http://127.0.0.1:8080
    python3 samples/send_readings.py --url http://127.0.0.1:8092

What it sends (one batch, then the same batch again):
  0  a valid GPS fix recorded just now
  1  a valid GPS fix recorded 30 s ago (arrives late -> DELAYED, kept as history)
  2  a GPS fix 60 s in the future           -> rejected (clock error, not clamped)
  3  a battery reading with SoC = 140 %      -> rejected (out of range)
  4  a motion sample with a missing field    -> rejected
  5  a reading from an unknown sensor        -> rejected
Then: the identical batch again               -> every valid reading is a duplicate
And:  a request with a naive timestamp        -> HTTP 422 for the whole batch
"""

import argparse
import json
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta


def post(url: str, token: str, body: object) -> tuple[int, object]:
    req = urllib.request.Request(  # noqa: S310 - local URL
        url + "/internal/ingest",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "X-Ingest-Token": token},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--token", default="demo-ingest-token", help="BOATWATCH_INGEST_TOKEN")
    args = parser.parse_args()

    now = datetime.now(UTC)
    gps = {"lat": 13.0512, "lon": 80.3109, "sog_kn": 4.2, "cog_deg": 87.5, "satellites": 10}
    batch = {
        "session_id": str(uuid.uuid4()),
        "readings": [
            {"sensor_id": "gps", "seq": 1, "recorded_at": now.isoformat(), "payload": gps},
            {"sensor_id": "gps", "seq": 0, "recorded_at": (now - timedelta(seconds=30)).isoformat(), "payload": gps},
            {"sensor_id": "gps", "seq": 2, "recorded_at": (now + timedelta(seconds=60)).isoformat(), "payload": gps},
            {"sensor_id": "battery", "seq": 0, "recorded_at": now.isoformat(),
             "payload": {"soc_pct": 140, "voltage_v": 25.9, "current_a": 9.5, "temp_c": 27.8}},
            {"sensor_id": "motion", "seq": 0, "recorded_at": now.isoformat(), "payload": {"roll_deg": 1.0}},
            {"sensor_id": "radar", "seq": 0, "recorded_at": now.isoformat(), "payload": {}},
        ],
    }  # fmt: skip
    print("== first send ==")
    status, body = post(args.url, args.token, batch)
    print(status, json.dumps(body, indent=2))
    print("\n== the same batch again (a replay) ==")
    status, body = post(args.url, args.token, batch)
    print(status, json.dumps(body, indent=2))
    print("\n== naive timestamp (no timezone) ==")
    bad = {"session_id": str(uuid.uuid4()), "readings": [{"sensor_id": "gps", "seq": 0,
           "recorded_at": "2026-12-23T10:00:00", "payload": gps}]}  # fmt: skip
    status, body = post(args.url, args.token, bad)
    print(status, json.dumps(body, indent=2))


if __name__ == "__main__":
    main()
