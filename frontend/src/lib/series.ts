// Chart series: history from the API, extended with live values from the
// WebSocket. Points are placed by recorded_at (measurement time), never by
// arrival time. A gap in the data becomes a null point so the line breaks
// instead of being drawn across time when no readings existed.

import type { HistoryResponse, Sensor } from "../api/types";

export interface ChartPoint {
  t: number; // recorded time, ms since epoch
  late: boolean; // backfilled: arrived after the delay limit
  [field: string]: number | boolean | null;
}

export interface Series {
  points: ChartPoint[];
  gapMs: number;
}

/** Two points further apart than this are drawn with a break between them. */
export function gapThresholdMs(sensor: Sensor, bucketS: number): number {
  const spacing = Math.max(bucketS, sensor.thresholds.expected_period_s, 0.25);
  return Math.max(sensor.thresholds.silent_after_s, 2.5 * spacing) * 1000;
}

function gapPoint(t: number, fields: string[]): ChartPoint {
  const p: ChartPoint = { t, late: false };
  for (const f of fields) p[f] = null;
  return p;
}

export function withGaps(points: ChartPoint[], fields: string[], gapMs: number): ChartPoint[] {
  const out: ChartPoint[] = [];
  for (const p of points) {
    const prev = out[out.length - 1];
    if (prev && p.t - prev.t > gapMs) out.push(gapPoint(prev.t + 1, fields));
    out.push(p);
  }
  return out;
}

export function fromHistory(history: HistoryResponse, sensor: Sensor): Series {
  const fields = sensor.chart_fields;
  const gapMs = gapThresholdMs(sensor, history.bucket_s);
  const points = history.points.map((hp) => {
    const p: ChartPoint = { t: new Date(hp.t).getTime(), late: hp.late };
    for (const f of fields) {
      const v = hp.values[f] ?? null;
      p[f] = v;
      p[`${f}__late`] = hp.late ? v : null;
    }
    return p;
  });
  return { points: withGaps(points, fields, gapMs), gapMs };
}

/** Append the sensor's newest value if it is newer than the last point. */
export function appendLive(series: Series, sensor: Sensor, windowMs: number, nowMs: number): Series {
  const latest = sensor.latest;
  if (!latest) return series;
  const t = new Date(latest.recorded_at).getTime();
  const last = series.points[series.points.length - 1];
  if (last && t <= last.t) return series; // old readings never extend the live edge
  const fields = sensor.chart_fields;
  const point: ChartPoint = { t, late: false };
  for (const f of fields) {
    point[f] = latest.values[f] ?? null;
    point[`${f}__late`] = null;
  }
  const next = [...series.points];
  if (last && t - last.t > series.gapMs) next.push(gapPoint(last.t + 1, fields));
  next.push(point);
  const cutoff = nowMs - windowMs;
  const firstKept = next.findIndex((p) => p.t >= cutoff);
  return { ...series, points: firstKept > 0 ? next.slice(firstKept) : next };
}
