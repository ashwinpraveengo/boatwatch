import { Anchor, LogOut, Radio, ShieldCheck, Eye } from "lucide-react";
import type { User } from "../api/types";
import { formatAge, formatUtcTime } from "../lib/format";
import type { LinkStatus } from "../lib/trust";
import { Button, StatusBadge } from "./ui";

const LINK: Record<LinkStatus, { level: "ok" | "warn" | "crit" | "unknown"; label: string }> = {
  connecting: { level: "unknown", label: "Connecting" },
  live: { level: "ok", label: "Live" },
  reconnecting: { level: "warn", label: "Reconnecting" },
  offline: { level: "crit", label: "Disconnected" },
};

interface Props {
  user: User;
  vessel: { id: string; name: string } | null;
  link: LinkStatus;
  attempt: number;
  sinceLastMessageS: number | null;
  serverTimeIso: string | null;
  onLogout: () => void;
}

export function Header({ user, vessel, link, attempt, sinceLastMessageS, serverTimeIso, onLogout }: Props) {
  const l = LINK[link];
  return (
    <header className="border-b border-ink-700 bg-ink-900">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
        <div className="flex items-center gap-2.5">
          <Anchor aria-hidden="true" className="h-6 w-6 text-accent" />
          <div>
            <h1 className="text-lg leading-tight font-bold tracking-tight">BoatWatch</h1>
            <p className="text-xs text-ink-300">
              Sensor health console · {vessel ? `${vessel.id} “${vessel.name}”` : "vessel —"}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-3" aria-live="polite">
          <span className="flex items-center gap-2 text-xs text-ink-300">
            <Radio aria-hidden="true" className="h-4 w-4" />
            Server link
          </span>
          <StatusBadge level={l.level} label={l.label + (link === "reconnecting" || link === "offline" ? ` (try ${attempt})` : "")} />
          {link !== "live" && sinceLastMessageS !== null && (
            <span className="text-xs text-ink-300">last update {formatAge(sinceLastMessageS)} ago</span>
          )}
        </div>

        <p className="text-xs text-ink-300" title="This console only talks to the local BoatWatch server. It does not need, or use, the internet.">
          Local network only · no internet needed
        </p>

        <div className="ml-auto flex items-center gap-4">
          <span className="num text-sm text-ink-300" aria-label="Server time">
            {formatUtcTime(serverTimeIso)}
          </span>
          <span className="flex items-center gap-2 text-sm">
            {user.role === "operator" ? (
              <ShieldCheck aria-hidden="true" className="h-4 w-4 text-accent" />
            ) : (
              <Eye aria-hidden="true" className="h-4 w-4 text-ink-300" />
            )}
            <span>{user.display_name}</span>
            <span className="rounded border border-ink-600 px-1.5 py-0.5 text-[11px] font-semibold tracking-wide text-ink-300 uppercase">
              {user.role}
            </span>
          </span>
          <Button variant="ghost" onClick={onLogout} aria-label="Sign out">
            <LogOut aria-hidden="true" className="h-4 w-4" /> Sign out
          </Button>
        </div>
      </div>
    </header>
  );
}

export function ConnectionBanner({ link, attempt, sinceLastMessageS }: { link: LinkStatus; attempt: number; sinceLastMessageS: number | null }) {
  if (link === "live") return null;
  const first = link === "connecting";
  return (
    <div role="alert" className={`border-b px-4 py-2.5 text-sm ${first ? "border-ink-700 bg-ink-850 text-ink-300" : "border-crit/50 bg-crit/15 text-crit"}`}>
      <div className="mx-auto max-w-[1600px]">
        {first ? (
          "Connecting to the BoatWatch server…"
        ) : (
          <>
            <strong>Connection to the BoatWatch server lost</strong> (reconnecting, attempt {attempt}
            {sinceLastMessageS !== null ? `; last update ${formatAge(sinceLastMessageS)} ago` : ""}). Every value on this
            screen is the last one received and is <strong>not verified as live</strong>.
          </>
        )}
      </div>
    </div>
  );
}
