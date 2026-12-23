import { BatteryMedium, Clock, Hourglass, Navigation, OctagonX, Snowflake, Waves, WifiOff, type LucideIcon } from "lucide-react";
import type { Sensor } from "../api/types";
import { formatAge, formatUtcTime, formatValue } from "../lib/format";
import type { Series } from "../lib/series";
import { sensorVerdict, type LinkStatus } from "../lib/trust";
import { SensorChart } from "./SensorChart";
import { LEVEL_BOX, StatusBadge } from "./ui";

const KIND_ICON: Record<string, LucideIcon> = { gps: Navigation, battery: BatteryMedium, motion: Waves };
const STATE_ICON: Partial<Record<Sensor["state"], LucideIcon>> = { silent: WifiOff, frozen: Snowflake, delayed: Hourglass };

// Values shown big on each card; the rest are listed underneath.
const PRIMARY: Record<string, string[]> = {
  gps: ["lat", "lon", "sog_kn", "cog_deg"],
  battery: ["soc_pct", "voltage_v", "current_a"],
  motion: ["roll_deg", "pitch_deg", "accel_z_ms2"],
};

interface Props {
  sensor: Sensor;
  link: LinkStatus;
  elapsedS: number; // seconds since the snapshot carrying `sensor` arrived
  series: Series | null;
  seriesError: string | null;
  serverNowMs: number;
}

function Row({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-0.5">
      <dt className="text-ink-300">{label}</dt>
      <dd className="num text-right text-ink-100" title={hint}>
        {value}
      </dd>
    </div>
  );
}

export function SensorCard({ sensor, link, elapsedS, series, seriesError, serverNowMs }: Props) {
  // Ages keep growing between messages (and while disconnected): the server's
  // value at send time plus the time since we received it.
  const age = sensor.age_s === null ? null : sensor.age_s + elapsedS;
  const sinceArrival = sensor.since_last_arrival_s === null ? null : sensor.since_last_arrival_s + elapsedS;
  const verdict = sensorVerdict(sensor, link, age);
  const KindIcon = KIND_ICON[sensor.kind] ?? Clock;
  const values = sensor.latest?.values ?? {};
  const primary = PRIMARY[sensor.kind] ?? sensor.fields.map((f) => f.name);
  const fieldsByName = new Map(sensor.fields.map((f) => [f.name, f]));
  const secondary = sensor.fields.filter((f) => !primary.includes(f.name));
  const activeOthers = (["silent", "frozen", "delayed"] as const).filter(
    (k) => sensor.checks[k]?.condition === "active" && k !== sensor.state,
  );
  const headingId = `sensor-${sensor.id}`;

  return (
    <article aria-labelledby={headingId} className={`flex flex-col rounded-lg border bg-ink-900 ${verdict.level === "ok" ? "border-ink-700" : LEVEL_BOX[verdict.level].split(" ")[0]}`}>
      <div className="flex items-start justify-between gap-3 border-b border-ink-700 px-4 py-3">
        <div className="flex items-center gap-2">
          <KindIcon aria-hidden="true" className="h-5 w-5 text-ink-300" />
          <div>
            <h3 id={headingId} className="font-semibold">
              {sensor.name}
            </h3>
            <p className="text-xs text-ink-400">
              {sensor.expected_hz} Hz · {sensor.description}
            </p>
          </div>
        </div>
        <StatusBadge level={verdict.level} label={verdict.label} icon={link === "live" ? STATE_ICON[sensor.state] : undefined} />
      </div>

      <div className="space-y-3 px-4 py-3">
        <p className={`text-sm ${verdict.level === "ok" ? "text-ink-300" : "text-ink-100"}`}>
          <span className="font-medium">{verdict.headline}</span>
          {sensor.state !== "healthy" && sensor.state !== "unknown" && link === "live" && (
            <span className="mt-1 block text-ink-300">{sensor.explanation}</span>
          )}
          {activeOthers.length > 0 && link === "live" && (
            <span className="mt-1 block text-ink-300">Also active: {activeOthers.join(", ")}.</span>
          )}
        </p>

        <div className={`rounded border px-3 py-2 ${verdict.live ? "border-ink-700" : "border-dashed border-ink-600"}`}>
          <p className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold tracking-wide uppercase">
            {verdict.live ? (
              <span className="text-ok">Current value</span>
            ) : (
              <span className="flex items-center gap-1 text-warn">
                <OctagonX aria-hidden="true" className="h-3 w-3" /> Last known value · not live
              </span>
            )}
          </p>
          {sensor.latest ? (
            <dl className={`grid grid-cols-2 gap-x-4 gap-y-1 ${verdict.live ? "" : "opacity-60"}`}>
              {primary.map((name) => {
                const f = fieldsByName.get(name);
                if (!f) return null;
                return (
                  <div key={name}>
                    <dt className="text-xs text-ink-400">{f.label}</dt>
                    <dd className="num text-lg leading-tight">
                      {formatValue(values[name], f.resolution)}
                      <span className="ml-1 text-xs text-ink-400">{f.unit}</span>
                    </dd>
                  </div>
                );
              })}
            </dl>
          ) : (
            <p className="py-3 text-sm text-ink-300">No reading has been received from this sensor yet.</p>
          )}
          {sensor.latest && secondary.length > 0 && (
            <p className={`num mt-2 text-xs text-ink-300 ${verdict.live ? "" : "opacity-60"}`}>
              {secondary.map((f) => `${f.label} ${formatValue(values[f.name], f.resolution)}${f.unit ? " " + f.unit : ""}`).join(" · ")}
            </p>
          )}
        </div>

        <dl className="text-sm">
          <Row label="Reading age" value={formatAge(age)} hint="Now minus the time the sensor recorded the newest value (recorded_at)." />
          <Row label="Recorded at" value={formatUtcTime(sensor.latest?.recorded_at, true)} hint="Sensor clock: when the value was measured." />
          <Row label="Last arrival" value={sinceArrival === null ? "—" : `${formatAge(sinceArrival)} ago`} hint="Server clock: time since any reading from this sensor arrived (received_at)." />
          <Row
            label="Transport delay"
            value={sensor.latest ? `${sensor.latest.transport_delay_s.toFixed(2)} s` : "—"}
            hint="received_at minus recorded_at for the newest value."
          />
          <Row label="Last on-time arrival" value={formatUtcTime(sensor.last_on_time_at)} hint="When a reading last arrived within the delay limit." />
        </dl>

        <SensorChart sensor={sensor} series={series} error={seriesError} serverNowMs={serverNowMs} />

        <p className="num text-[11px] text-ink-400">
          {sensor.counters.readings.toLocaleString()} readings · {sensor.counters.late} late · {sensor.counters.out_of_order} out of order ·{" "}
          {sensor.counters.duplicates} duplicates ignored
        </p>
        <details className="text-xs text-ink-400">
          <summary className="cursor-pointer select-none hover:text-ink-300">Detection limits</summary>
          <ul className="mt-1 space-y-0.5">
            <li>Silent after {sensor.thresholds.silent_after_s} s without a reading (expected every {sensor.thresholds.expected_period_s} s)</li>
            <li>Late if received more than {sensor.thresholds.delayed_after_s} s after it was recorded</li>
            <li>Frozen if {sensor.thresholds.frozen_rule}</li>
            <li>An alert closes after the fault stays clear for {sensor.thresholds.recovery_hold_s} s</li>
          </ul>
        </details>
      </div>
    </article>
  );
}
