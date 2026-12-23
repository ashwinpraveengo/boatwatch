import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api } from "../api/client";
import type { AuditEvent } from "../api/types";
import { formatUtcDateTime } from "../lib/format";
import { Button, Panel, StatusBadge } from "./ui";

const OUTCOME = { success: "ok", denied: "crit", rejected: "warn" } as const;

/** Operators only (the API refuses viewers too). */
export function AuditPanel({ token, refreshKey }: { token: string; refreshKey: number }) {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api
      .audit(token)
      .then((r) => !cancelled && (setEvents(r.events), setError(null)))
      .catch((e: unknown) => !cancelled && setError(e instanceof Error ? e.message : "failed"));
    return () => {
      cancelled = true;
    };
  }, [token, refreshKey, nonce]);

  return (
    <Panel
      title="Audit log"
      id="audit-heading"
      actions={
        <Button variant="ghost" onClick={() => setNonce((n) => n + 1)} aria-label="Refresh audit log">
          <RefreshCw aria-hidden="true" className="h-3.5 w-3.5" /> Refresh
        </Button>
      }
    >
      <p className="mb-2 text-xs text-ink-400">Append-only record of acknowledgements, fault commands and refused attempts.</p>
      {error && <p role="alert" className="text-sm text-crit">Could not load audit log: {error}</p>}
      {events && events.length === 0 && <p className="text-sm text-ink-400">Nothing recorded yet.</p>}
      {events && events.length > 0 && (
        <div tabIndex={0} role="region" aria-label="Audit events" className="max-h-80 overflow-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-ink-400">
              <tr>
                <th scope="col" className="py-1 pr-3 font-medium">Time</th>
                <th scope="col" className="py-1 pr-3 font-medium">Who</th>
                <th scope="col" className="py-1 pr-3 font-medium">Action</th>
                <th scope="col" className="py-1 pr-3 font-medium">Target</th>
                <th scope="col" className="py-1 font-medium">Outcome</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id} className="border-t border-ink-700/70">
                  <td className="num py-1.5 pr-3 whitespace-nowrap text-ink-300">{formatUtcDateTime(e.occurred_at)}</td>
                  <td className="py-1.5 pr-3">
                    {e.username} <span className="text-ink-400">({e.role})</span>
                  </td>
                  <td className="num py-1.5 pr-3">{e.action}</td>
                  <td className="num py-1.5 pr-3 text-ink-300">{e.target ?? "—"}</td>
                  <td className="py-1.5">
                    <StatusBadge size="sm" level={OUTCOME[e.outcome]} label={e.outcome} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
