// "Can the operator trust this number?" - one verdict per sensor card.
//
// The server's state is the main input, but the console adds two guards of
// its own, because a screen that is not receiving updates must never keep
// showing a green "live" badge:
//   1. If the live link to the server is not up, nothing is verified.
//   2. If the value has aged past the silence limit since the last update we
//      received (e.g. the link stalled), it is not treated as live either.

import type { Sensor } from "../api/types";

export type LinkStatus = "connecting" | "live" | "reconnecting" | "offline";
export type Level = "ok" | "warn" | "crit" | "unknown";

export interface Verdict {
  level: Level;
  label: string; // short badge text
  headline: string; // one sentence for the card
  live: boolean; // may the value be presented as current?
}

export function sensorVerdict(sensor: Sensor, link: LinkStatus, ageNow: number | null): Verdict {
  if (link !== "live") {
    return {
      level: "unknown",
      label: "UNVERIFIED",
      headline: "Console is not connected to the server: showing the last value received, which may be out of date.",
      live: false,
    };
  }
  switch (sensor.state) {
    case "healthy":
      if (ageNow !== null && ageNow > sensor.thresholds.silent_after_s) {
        return {
          level: "unknown",
          label: "UNVERIFIED",
          headline: `No update for ${ageNow.toFixed(1)} s; waiting for the server to confirm.`,
          live: false,
        };
      }
      return { level: "ok", label: "LIVE", headline: "Live and plausible: safe to rely on.", live: true };
    case "silent":
      return { level: "crit", label: "NOT LIVE · SILENT", headline: "Sensor has stopped reporting. Value below is the last one received.", live: false };
    case "frozen":
      return { level: "crit", label: "FROZEN · DO NOT TRUST", headline: "Readings keep arriving but the value is stuck. Do not rely on it.", live: false };
    case "delayed":
      return { level: "warn", label: "LATE DATA", headline: "Old readings are arriving late; they are filed as history, not shown as live.", live: false };
    case "unknown":
      return { level: "unknown", label: "NO DATA YET", headline: sensor.explanation, live: false };
  }
}

export function overallVerdict(sensors: Sensor[], link: LinkStatus): { level: Level; text: string } {
  if (link !== "live") return { level: "unknown", text: "Not connected - sensor states cannot be verified" };
  if (sensors.length === 0) return { level: "unknown", text: "Waiting for sensor data" };
  const bad = sensors.filter((s) => s.state === "silent" || s.state === "frozen").length;
  const late = sensors.filter((s) => s.state === "delayed").length;
  const unknown = sensors.filter((s) => s.state === "unknown").length;
  const n = sensors.length;
  if (bad) return { level: "crit", text: `${bad} of ${n} sensors cannot be trusted` };
  if (late) return { level: "warn", text: `${late} of ${n} sensors receiving late data` };
  if (unknown) return { level: "unknown", text: `${unknown} of ${n} sensors not confirmed yet` };
  return { level: "ok", text: `All ${n} sensors live and trustworthy` };
}
