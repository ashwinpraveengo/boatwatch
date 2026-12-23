// Short history chart. X axis is recorded time (when values were measured),
// not arrival time. Gaps are left as gaps. Readings that arrived late
// (backfilled after a link drop) are drawn as amber dots on top of the line.

import { memo } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Sensor } from "../api/types";
import { decimalsFor } from "../lib/format";
import type { Series } from "../lib/series";
import { WINDOW_S } from "../hooks/useSeries";

const COLORS = ["#5cc8ff", "#c4a7ff"];

function tick(ms: number): string {
  return new Date(ms).toISOString().slice(14, 19);
}

interface Props {
  sensor: Sensor;
  series: Series | null;
  error: string | null;
  serverNowMs: number;
}

function SensorChartInner({ sensor, series, error, serverNowMs }: Props) {
  const fields = sensor.chart_fields.map((name) => sensor.fields.find((f) => f.name === name)).filter((f) => f !== undefined);
  const label = fields.map((f) => `${f.label} (${f.unit})`).join(", ");
  const hasLate = series?.points.some((p) => p.late) ?? false;
  // Round the window edge to 1 s so the axis does not re-layout every frame.
  const end = Math.ceil(serverNowMs / 1000) * 1000;

  return (
    <figure className="rounded border border-ink-700 bg-ink-950/60 p-2">
      <figcaption className="mb-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-300">
        <span>
          Last {WINDOW_S / 60} min · {label} · by recorded time (UTC mm:ss)
        </span>
        {hasLate && (
          <span className="flex items-center gap-1 text-warn">
            <span aria-hidden="true" className="inline-block h-2 w-2 rounded-full bg-warn" /> backfilled (arrived late)
          </span>
        )}
      </figcaption>
      <div className="h-36" role="img" aria-label={`${sensor.name} history chart: ${label}`}>
        {error ? (
          <p className="pt-10 text-center text-xs text-crit">History unavailable: {error}</p>
        ) : !series ? (
          <p className="pt-10 text-center text-xs text-ink-400">Loading history…</p>
        ) : series.points.length === 0 ? (
          <p className="pt-10 text-center text-xs text-ink-400">No readings in the last {WINDOW_S / 60} minutes.</p>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={series.points} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="#233450" strokeDasharray="3 3" />
              <XAxis
                dataKey="t"
                type="number"
                domain={[end - WINDOW_S * 1000, end]}
                tickFormatter={tick}
                stroke="#7d8fab"
                fontSize={10}
                allowDataOverflow
              />
              <YAxis
                stroke="#7d8fab"
                fontSize={10}
                width={52}
                domain={["auto", "auto"]}
                tickFormatter={(v: number) => String(Number(v.toFixed(Math.min(3, decimalsFor(fields[0]?.resolution ?? 1) + 1))))}
              />
              <Tooltip
                contentStyle={{ background: "#0c1526", border: "1px solid #34496b", fontSize: 12 }}
                labelFormatter={(v) => new Date(Number(v)).toISOString().slice(11, 22) + " UTC"}
              />
              {fields.map((f, i) => (
                <Line
                  key={f.name}
                  dataKey={f.name}
                  name={`${f.label} (${f.unit})`}
                  stroke={COLORS[i % COLORS.length]}
                  dot={false}
                  strokeWidth={1.5}
                  isAnimationActive={false}
                  connectNulls={false}
                />
              ))}
              {fields.map((f) => (
                <Line
                  key={`${f.name}-late`}
                  dataKey={`${f.name}__late`}
                  name={`${f.label} (backfilled)`}
                  stroke="transparent"
                  dot={{ r: 2, fill: "#f5b942", stroke: "#f5b942" }}
                  isAnimationActive={false}
                  legendType="none"
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
    </figure>
  );
}

export const SensorChart = memo(SensorChartInner);
