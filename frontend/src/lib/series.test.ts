import { describe, expect, it } from "vitest";
import type { HistoryResponse } from "../api/types";
import { sensorFixture } from "../test-fixtures";
import { appendLive, fromHistory, gapThresholdMs } from "./series";

const T0 = Date.parse("2026-12-23T10:00:00Z");

function history(seconds: number[], late: number[] = []): HistoryResponse {
  return {
    sensor_id: "gps",
    start: "",
    end: "",
    bucket_s: 1,
    fields: [],
    points: seconds.map((s) => ({
      t: new Date(T0 + s * 1000).toISOString(),
      values: { sog_kn: 4 + s / 100 },
      count: 1,
      late: late.includes(s),
    })),
  };
}

describe("chart series", () => {
  it("breaks the line where readings are missing instead of joining across the gap", () => {
    const sensor = sensorFixture();
    expect(gapThresholdMs(sensor, 1)).toBe(3000);
    const series = fromHistory(history([0, 1, 2, 10, 11]), sensor);
    const values = series.points.map((p) => p.sog_kn);
    expect(values).toEqual([4, 4.01, 4.02, null, 4.1, 4.11]);
  });

  it("marks backfilled points separately so they can be drawn differently", () => {
    const series = fromHistory(history([0, 1, 2], [1]), sensorFixture());
    expect(series.points.map((p) => p["sog_kn__late"])).toEqual([null, 4.01, null]);
  });

  it("appends a newer live value but never an older one", () => {
    const sensor = sensorFixture();
    const series = fromHistory(history([8, 9]), sensor);
    const newer = appendLive(series, sensor, 120_000, T0 + 11_000); // latest recorded at T0+10 s
    expect(newer.points.at(-1)?.t).toBe(T0 + 10_000);
    const older = sensorFixture({ latest: { ...sensor.latest!, recorded_at: "2026-12-23T10:00:05Z" } });
    expect(appendLive(newer, older, 120_000, T0 + 11_000)).toBe(newer);
  });

  it("drops points that fall out of the time window", () => {
    const sensor = sensorFixture();
    const series = fromHistory(history([0, 1, 2]), sensor);
    const later = appendLive(series, sensor, 9_000, T0 + 11_000);
    expect(later.points.every((p) => p.t >= T0 + 2_000)).toBe(true);
  });
});
