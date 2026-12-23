#!/usr/bin/env python3
"""Measure how much disk one stored reading really costs.

Reads PostgreSQL's own size functions for sensor_readings: heap (the rows),
each index, and TOAST, and divides by the row count. Run it after the stack
has collected a decent number of readings (e.g. after the 10-minute run).

Usage: python3 scripts/storage_report.py [--compose-project boatwatch]
"""

import argparse
import json
from pathlib import Path

from bwclient import now_utc, psql

SQL = """
SELECT count(*),
       pg_relation_size('sensor_readings'),
       pg_indexes_size('sensor_readings'),
       pg_total_relation_size('sensor_readings'),
       coalesce(pg_total_relation_size(reltoastrelid), 0)
FROM sensor_readings, pg_class WHERE pg_class.relname = 'sensor_readings'
GROUP BY reltoastrelid
"""
INDEX_SQL = """
SELECT indexrelid::regclass, pg_relation_size(indexrelid)
FROM pg_index WHERE indrelid = 'sensor_readings'::regclass ORDER BY 1
"""
PER_SENSOR_SQL = "SELECT sensor_id, count(*), avg(pg_column_size(payload))::int FROM sensor_readings GROUP BY 1 ORDER BY 1"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compose-project", default="boatwatch")
    parser.add_argument("--out", default="measurements")
    args = parser.parse_args()

    psql(args.compose_project, "VACUUM ANALYZE sensor_readings")  # settle the visibility map and stats
    rows, heap, indexes, total, toast = (int(x) for x in psql(args.compose_project, SQL).split("|"))
    index_sizes = {name: int(size) for name, size in (line.split("|") for line in psql(args.compose_project, INDEX_SQL).splitlines())}
    per_sensor = {
        sid: {"rows": int(n), "avg_payload_bytes": int(p)}
        for sid, n, p in (line.split("|") for line in psql(args.compose_project, PER_SENSOR_SQL).splitlines())
    }
    report = {
        "measured_at": now_utc().isoformat(),
        "rows": rows,
        "heap_bytes": heap,
        "index_bytes": indexes,
        "toast_bytes": toast,
        "total_bytes": total,
        "bytes_per_row": {
            "heap": round(heap / rows, 1),
            "indexes": round(indexes / rows, 1),
            "total": round(total / rows, 1),
        },
        "indexes": {k: {"bytes": v, "per_row": round(v / rows, 1)} for k, v in index_sizes.items()},
        "per_sensor": per_sensor,
        "database_bytes": int(psql(args.compose_project, "SELECT pg_database_size('boatwatch')")),
    }
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    path = out / f"storage-{report['measured_at'][:19].replace(':', '')}.json"
    path.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    print(f"raw results: {path}")


if __name__ == "__main__":
    main()
