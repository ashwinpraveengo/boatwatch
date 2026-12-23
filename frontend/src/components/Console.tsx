import { useState } from "react";
import type { Sensor, User } from "../api/types";
import { useAlerts } from "../hooks/useAlerts";
import { useLive } from "../hooks/useLive";
import { useSeries } from "../hooks/useSeries";
import { useTicker } from "../hooks/useTicker";
import { AlertsPanel } from "./AlertsPanel";
import { AuditPanel } from "./AuditPanel";
import { FaultPanel } from "./FaultPanel";
import { ConnectionBanner, Header } from "./Header";
import { Overview } from "./Overview";
import { SensorCard } from "./SensorCard";
import type { LinkStatus } from "../lib/trust";

const TICK_MS = 250; // display refresh; ingestion runs at 22 readings/s regardless

function SensorSlot({ token, sensor, link, elapsedS, connectedEpoch, serverNowMs }: {
  token: string;
  sensor: Sensor;
  link: LinkStatus;
  elapsedS: number;
  connectedEpoch: number;
  serverNowMs: number;
}) {
  const { series, error } = useSeries(token, sensor, connectedEpoch, serverNowMs);
  return <SensorCard sensor={sensor} link={link} elapsedS={elapsedS} series={series} seriesError={error} serverNowMs={serverNowMs} />;
}

export function Console({ token, user, onLogout, onSessionExpired }: { token: string; user: User; onLogout: () => void; onSessionExpired: () => void }) {
  const live = useLive(token, onSessionExpired);
  const perfNow = useTicker(TICK_MS);
  const [auditKey, setAuditKey] = useState(0);
  const snapshot = live.snapshot;
  const message = snapshot?.message;
  const alerts = useAlerts(token, message?.alerts.version, live.connectedEpoch);

  // Seconds since the snapshot on screen arrived. Every displayed age adds this,
  // so ages keep growing if updates stop.
  const elapsedS = snapshot ? Math.max(0, (perfNow - snapshot.receivedAt) / 1000) : 0;
  const serverNowMs = message ? new Date(message.server_time).getTime() + elapsedS * 1000 : 0;
  const sinceLastMessageS = live.lastMessageAt === null ? null : Math.max(0, (perfNow - live.lastMessageAt) / 1000);
  const refreshHz = message ? Math.round(1000 / TICK_MS) : null;

  return (
    <div className="min-h-screen">
      <Header
        user={user}
        vessel={message?.vessel ?? null}
        link={live.status}
        attempt={live.attempt}
        sinceLastMessageS={sinceLastMessageS}
        serverTimeIso={message ? new Date(serverNowMs).toISOString() : null}
        onLogout={onLogout}
      />
      <ConnectionBanner link={live.status} attempt={live.attempt} sinceLastMessageS={sinceLastMessageS} />
      <main className="mx-auto max-w-[1600px] space-y-4 px-4 py-4">
        {!message ? (
          <p className="py-16 text-center text-ink-300">Waiting for the first update from the server…</p>
        ) : (
          <>
            <Overview
              sensors={message.sensors}
              link={live.status}
              openAlerts={message.alerts.open.length}
              unacknowledged={alerts.data?.unacknowledged ?? message.alerts.unacknowledged}
              elapsedS={elapsedS}
              refreshHz={refreshHz}
            />
            <section aria-label="Sensors" className="grid grid-cols-1 gap-4 lg:grid-cols-2 xl:grid-cols-3">
              {message.sensors.map((s) => (
                <SensorSlot
                  key={s.id}
                  token={token}
                  sensor={s}
                  link={live.status}
                  elapsedS={elapsedS}
                  connectedEpoch={live.connectedEpoch}
                  serverNowMs={serverNowMs}
                />
              ))}
            </section>
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-[3fr_2fr]">
              <AlertsPanel
                token={token}
                role={user.role}
                data={alerts.data}
                error={alerts.error}
                nowMs={serverNowMs}
                onChanged={() => {
                  alerts.refresh();
                  setAuditKey((k) => k + 1);
                }}
              />
              <FaultPanel
                token={token}
                role={user.role}
                status={message.simulator}
                serverNowMs={serverNowMs}
                onCommand={() => setAuditKey((k) => k + 1)}
              />
            </div>
            {user.role === "operator" && <AuditPanel token={token} refreshKey={auditKey + (message.alerts.version ?? 0)} />}
          </>
        )}
      </main>
    </div>
  );
}
