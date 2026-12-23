import type { Sensor } from "../api/types";
import { overallVerdict, sensorVerdict, type LinkStatus } from "../lib/trust";
import { LEVEL_BOX, LEVEL_ICON } from "./ui";

interface Props {
  sensors: Sensor[];
  link: LinkStatus;
  openAlerts: number;
  unacknowledged: number;
  elapsedS: number;
  refreshHz: number | null;
}

function Stat({ label, value, tone = "text-ink-100" }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="min-w-24">
      <dt className="text-[11px] tracking-wide text-ink-400 uppercase">{label}</dt>
      <dd className={`num text-xl font-semibold ${tone}`}>{value}</dd>
    </div>
  );
}

export function Overview({ sensors, link, openAlerts, unacknowledged, elapsedS, refreshHz }: Props) {
  const overall = overallVerdict(sensors, link);
  const Icon = LEVEL_ICON[overall.level];
  const expectedRate = sensors.reduce((sum, s) => sum + s.expected_hz, 0);
  const trusted = sensors.filter((s) => sensorVerdict(s, link, s.age_s === null ? null : s.age_s + elapsedS).live).length;
  return (
    <section aria-label="Overview" className="flex flex-wrap items-center gap-x-8 gap-y-3 rounded-lg border border-ink-700 bg-ink-900 px-4 py-3">
      <p className={`flex items-center gap-2 rounded border px-3 py-2 text-base font-semibold ${LEVEL_BOX[overall.level]}`}>
        <Icon aria-hidden="true" className="h-5 w-5" />
        {overall.text}
      </p>
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        <Stat label="Trusted now" value={`${trusted} / ${sensors.length}`} tone={trusted === sensors.length ? "text-ok" : "text-crit"} />
        <Stat label="Active alerts" value={openAlerts} tone={openAlerts ? "text-crit" : "text-ink-100"} />
        <Stat label="Not acknowledged" value={unacknowledged} tone={unacknowledged ? "text-warn" : "text-ink-100"} />
        <Stat label="Expected readings" value={`${expectedRate} / s`} />
        <Stat label="Screen updates" value={refreshHz ? `${refreshHz} / s` : "—"} />
      </dl>
    </section>
  );
}
