// Formatting helpers. Times are shown in UTC: shore and vessel may be in
// different time zones, and UTC is what the backend stores.

export function formatAge(seconds: number | null): string {
  if (seconds === null || Number.isNaN(seconds)) return "—";
  const s = Math.max(0, seconds);
  if (s < 10) return `${s.toFixed(1)} s`;
  if (s < 60) return `${Math.floor(s)} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${Math.floor(s % 60)} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}

export function formatUtcTime(iso: string | null | undefined, withMillis = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const text = d.toISOString().slice(11, withMillis ? 23 : 19);
  return `${text} UTC`;
}

export function formatUtcDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toISOString().slice(0, 10)} ${d.toISOString().slice(11, 19)} UTC`;
}

/** Decimal places implied by a sensor field's resolution (0.01 -> 2). */
export function decimalsFor(resolution: number): number {
  if (!(resolution > 0) || resolution >= 1) return 0;
  return Math.min(6, Math.round(-Math.log10(resolution)));
}

/** Show values at the sensor's full resolution, so the screen never hides a
 * change that the detector can see (and never invents precision). */
export function formatValue(value: number | undefined, resolution: number): string {
  if (value === undefined || !Number.isFinite(value)) return "—";
  return value.toFixed(decimalsFor(resolution));
}

export function formatDuration(fromIso: string, toIso: string | null, nowMs: number): string {
  const from = new Date(fromIso).getTime();
  const to = toIso ? new Date(toIso).getTime() : nowMs;
  return formatAge((to - from) / 1000);
}
