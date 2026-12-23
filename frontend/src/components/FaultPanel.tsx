// Fault injection for the *simulator*. Clearly marked as test equipment: it
// changes what the simulated boat sends, never anything on a real vessel.

import { useState } from "react";
import { FlaskConical, RotateCcw, Unplug } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { FaultCommand, Role, SimulatorStatus } from "../api/types";
import { formatAge, formatUtcTime } from "../lib/format";
import { Button, Panel } from "./ui";

const SENSORS = [
  { id: "gps", name: "GPS" },
  { id: "battery", name: "Battery" },
  { id: "motion", name: "Motion" },
] as const;

interface Props {
  token: string;
  role: Role;
  status: SimulatorStatus | null;
  serverNowMs: number;
  onCommand: () => void;
}

function since(iso: string, nowMs: number): string {
  return `since ${formatUtcTime(iso)} (${formatAge((nowMs - new Date(iso).getTime()) / 1000)})`;
}

export function FaultPanel({ token, role, status, serverNowMs, onCommand }: Props) {
  const [busy, setBusy] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ ok: boolean; text: string } | null>(null);
  const canControl = role === "operator" && status?.reachable === true;
  const faults = status?.faults;
  const link = status?.link;

  async function send(key: string, command: FaultCommand) {
    setBusy(key);
    setFeedback(null);
    try {
      const result = await api.fault(token, command);
      setFeedback({ ok: true, text: result.message });
    } catch (e) {
      setFeedback({ ok: false, text: e instanceof ApiError ? e.message : "Command failed." });
    } finally {
      setBusy(null);
      onCommand();
    }
  }

  function toggle(fault: "silent" | "frozen", sensor: { id: string; name: string }, active: boolean) {
    const key = `${fault}:${sensor.id}`;
    const action = active ? "stop" : "start";
    return (
      <Button
        variant={active ? "danger" : "outline"}
        disabled={!canControl || busy !== null}
        onClick={() => send(key, { action, fault, sensor: sensor.id })}
        aria-pressed={active}
        className="w-full"
      >
        {busy === key ? "…" : active ? `Stop ${fault}` : `Make ${fault}`}
        <span className="sr-only"> {sensor.name}</span>
      </Button>
    );
  }

  const linkDown = Boolean(faults?.link_drop);

  return (
    <Panel
      title="Simulator test controls"
      id="faults-heading"
      className="hatched border-dashed border-warn/50"
      actions={
        <span className="flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-warn uppercase">
          <FlaskConical aria-hidden="true" className="h-3.5 w-3.5" /> Simulation only · not vessel controls
        </span>
      }
    >
      <p className="mb-3 text-xs text-ink-300">
        Injects faults into the simulated boat so you can watch the detector react. The detector is not told which fault
        is active; it works it out from the readings.
      </p>
      {role !== "operator" && (
        <p className="mb-3 rounded border border-ink-600 px-3 py-2 text-xs text-ink-300">
          Operator role required. Viewers can see which faults are active but cannot start or stop them.
        </p>
      )}
      {status && !status.reachable && (
        <p role="alert" className="mb-3 text-sm text-crit">Simulator unreachable: {status.error ?? "no response"}</p>
      )}

      <table className="w-full text-sm">
        <caption className="sr-only">Per-sensor faults</caption>
        <thead>
          <tr className="text-left text-xs text-ink-400">
            <th scope="col" className="pb-2 font-medium">Sensor</th>
            <th scope="col" className="pb-2 font-medium">Goes silent</th>
            <th scope="col" className="pb-2 font-medium">Value freezes</th>
          </tr>
        </thead>
        <tbody>
          {SENSORS.map((s) => {
            const silentSince = faults?.silent[s.id];
            const frozenSince = faults?.frozen[s.id];
            return (
              <tr key={s.id} className="border-t border-ink-700/70">
                <th scope="row" className="py-2 pr-2 text-left font-medium">
                  {s.name}
                  {(silentSince || frozenSince) && (
                    <span className="block text-[11px] font-normal text-warn">
                      {silentSince ? `silent ${since(silentSince, serverNowMs)}` : `frozen ${since(frozenSince!, serverNowMs)}`}
                    </span>
                  )}
                </th>
                <td className="py-2 pr-2">{toggle("silent", s, Boolean(silentSince))}</td>
                <td className="py-2">{toggle("frozen", s, Boolean(frozenSince))}</td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-ink-700/70 pt-3">
        <Button
          variant={linkDown ? "danger" : "outline"}
          disabled={!canControl || busy !== null}
          aria-pressed={linkDown}
          onClick={() => send("link", { action: linkDown ? "stop" : "start", fault: "link_drop" })}
        >
          <Unplug aria-hidden="true" className="h-4 w-4" />
          {busy === "link" ? "…" : linkDown ? "Restore link (send backlog)" : "Drop radio link"}
        </Button>
        <Button variant="ghost" disabled={!canControl || busy !== null} onClick={() => send("reset", { action: "reset" })}>
          <RotateCcw aria-hidden="true" className="h-4 w-4" /> Reset all faults
        </Button>
      </div>

      <p className="num mt-2 text-xs text-ink-300">
        {linkDown && faults?.link_drop ? `Link down ${since(faults.link_drop, serverNowMs)} · ` : ""}
        Buffered on boat: {link?.backlog ?? "—"} readings
        {link && link.backlog > 0 && !linkDown ? ` · replaying at ${link.replay_rate_per_s}/s, live first` : ""}
        {link && link.dropped_oldest > 0 ? ` · ${link.dropped_oldest} dropped (buffer full)` : ""}
      </p>

      <p role="status" aria-live="polite" className={`mt-2 min-h-5 text-sm ${feedback?.ok ? "text-ok" : "text-crit"}`}>
        {feedback?.text ?? ""}
      </p>
      {status?.seed !== undefined && (
        <p className="num text-[11px] text-ink-400">
          Seed {status.seed} · stream {status.session_id?.slice(0, 8)}
        </p>
      )}
    </Panel>
  );
}
