import { useState } from "react";
import { BellRing, CheckCircle2, Hourglass, Snowflake, WifiOff, type LucideIcon } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { Alert, AlertsResponse, FaultType, Role } from "../api/types";
import { formatDuration, formatUtcDateTime, formatUtcTime } from "../lib/format";
import { Button, Panel, StatusBadge } from "./ui";

const FAULT: Record<FaultType, { label: string; icon: LucideIcon }> = {
  silent: { label: "Sensor silent", icon: WifiOff },
  frozen: { label: "Value frozen", icon: Snowflake },
  delayed: { label: "Old readings arriving", icon: Hourglass },
};

interface Props {
  token: string;
  role: Role;
  data: AlertsResponse | null;
  error: string | null;
  nowMs: number;
  onChanged: () => void;
}

function AlertRow({ alert, role, token, nowMs, onChanged }: { alert: Alert; role: Role; token: string; nowMs: number; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const fault = FAULT[alert.fault_type];
  const Icon = fault.icon;

  async function acknowledge() {
    setBusy(true);
    setMessage(null);
    try {
      const result = await api.acknowledge(token, alert.id);
      setMessage({ ok: true, text: result.message });
      onChanged();
    } catch (e) {
      setMessage({ ok: false, text: e instanceof ApiError ? e.message : "Acknowledgement failed." });
      onChanged();
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="rounded border border-ink-700 bg-ink-850 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-start gap-2">
          <Icon aria-hidden="true" className={`mt-0.5 h-4 w-4 ${alert.severity === "critical" ? "text-crit" : "text-warn"}`} />
          <div>
            <p className="font-medium">
              {alert.sensor_name}: {fault.label}{" "}
              <span className={`ml-1 text-[11px] font-semibold uppercase ${alert.severity === "critical" ? "text-crit" : "text-warn"}`}>
                {alert.severity}
              </span>
            </p>
            <p className="num text-xs text-ink-400">
              #{alert.id} · detected {formatUtcDateTime(alert.detected_at)} · lasted{" "}
              {formatDuration(alert.detected_at, alert.resolved_at, nowMs)}
              {alert.fault_active ? " so far" : ""}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {alert.fault_active ? (
            <StatusBadge size="sm" level="crit" label="Fault active" />
          ) : (
            <StatusBadge size="sm" level="ok" label={`Recovered ${formatUtcTime(alert.resolved_at)}`} />
          )}
          {alert.acknowledged ? (
            <StatusBadge size="sm" level="unknown" icon={CheckCircle2} label={`Ack: ${alert.acknowledged_by} ${formatUtcTime(alert.acknowledged_at)}`} />
          ) : (
            <StatusBadge size="sm" level="warn" icon={BellRing} label="Not acknowledged" />
          )}
        </div>
      </div>
      <p className="mt-2 text-sm text-ink-300">{alert.message}</p>
      {!alert.acknowledged && (
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <Button
            variant="primary"
            onClick={acknowledge}
            disabled={busy || role !== "operator"}
            aria-describedby={role !== "operator" ? `ack-note-${alert.id}` : undefined}
          >
            {busy ? "Acknowledging…" : "Acknowledge"}
          </Button>
          {role !== "operator" && (
            <span id={`ack-note-${alert.id}`} className="text-xs text-ink-400">
              Operator role required. Viewers can see alerts but not acknowledge them.
            </span>
          )}
          {alert.fault_active && role === "operator" && (
            <span className="text-xs text-ink-400">Acknowledging does not clear the fault.</span>
          )}
        </div>
      )}
      {message && (
        <p role="status" className={`mt-2 text-xs ${message.ok ? "text-ok" : "text-crit"}`}>
          {message.text}
        </p>
      )}
    </li>
  );
}

export function AlertsPanel({ token, role, data, error, nowMs, onChanged }: Props) {
  const [tab, setTab] = useState<"open" | "past">("open");
  const list = data ? (tab === "open" ? data.open : data.past) : [];
  return (
    <Panel
      title="Alerts"
      id="alerts-heading"
      actions={
        <div role="tablist" aria-label="Alert list" className="flex gap-1">
          {(["open", "past"] as const).map((t) => (
            <button
              key={t}
              role="tab"
              type="button"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={`rounded px-2.5 py-1 text-xs font-medium ${tab === t ? "bg-ink-700 text-ink-100" : "text-ink-300 hover:bg-ink-800"}`}
            >
              {t === "open" ? `Active (${data?.open.length ?? 0})` : `History (${data?.past.length ?? 0})`}
            </button>
          ))}
        </div>
      }
    >
      {data && data.unacknowledged > 0 && (
        <p className="mb-3 text-xs text-warn">
          {data.unacknowledged} alert(s) not yet acknowledged{tab === "open" && data.open.every((a) => a.acknowledged) ? " (see History)" : ""}.
        </p>
      )}
      {error && <p role="alert" className="mb-3 text-sm text-crit">Could not load alerts: {error}</p>}
      {!data && !error && <p className="text-sm text-ink-400">Loading alerts…</p>}
      {data && list.length === 0 && (
        <p className="text-sm text-ink-400">
          {tab === "open" ? "No active faults. Every alert so far has recovered." : "No past alerts yet."}
        </p>
      )}
      <ul tabIndex={0} aria-label={tab === "open" ? "Active alerts" : "Alert history"} className="max-h-[32rem] space-y-2 overflow-y-auto pr-1">
        {list.map((a) => (
          <AlertRow key={a.id} alert={a} role={role} token={token} nowMs={nowMs} onChanged={onChanged} />
        ))}
      </ul>
    </Panel>
  );
}
