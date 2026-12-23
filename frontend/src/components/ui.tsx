import type { ButtonHTMLAttributes, ReactNode } from "react";
import { AlertTriangle, CheckCircle2, CircleHelp, OctagonX, type LucideIcon } from "lucide-react";
import type { Level } from "../lib/trust";

export const LEVEL_TEXT: Record<Level, string> = {
  ok: "text-ok",
  warn: "text-warn",
  crit: "text-crit",
  unknown: "text-unk",
};

export const LEVEL_BOX: Record<Level, string> = {
  ok: "border-ok/50 bg-ok/10 text-ok",
  warn: "border-warn/60 bg-warn/10 text-warn",
  crit: "border-crit/60 bg-crit/10 text-crit",
  unknown: "border-unk/50 bg-unk/10 text-unk",
};

export const LEVEL_ICON: Record<Level, LucideIcon> = {
  ok: CheckCircle2,
  warn: AlertTriangle,
  crit: OctagonX,
  unknown: CircleHelp,
};

/** Status is never colour alone: every badge has an icon and words. */
export function StatusBadge({ level, label, icon, size = "md" }: { level: Level; label: string; icon?: LucideIcon; size?: "sm" | "md" }) {
  const Icon = icon ?? LEVEL_ICON[level];
  const sizing = size === "sm" ? "px-2 py-0.5 text-[11px] gap-1" : "px-2.5 py-1 text-xs gap-1.5";
  return (
    <span className={`inline-flex items-center rounded border font-semibold tracking-wide uppercase ${sizing} ${LEVEL_BOX[level]}`}>
      <Icon aria-hidden="true" className={size === "sm" ? "h-3 w-3" : "h-3.5 w-3.5"} />
      {label}
    </span>
  );
}

export function Panel({ title, id, actions, children, className = "" }: { title: string; id: string; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section aria-labelledby={id} className={`rounded-lg border border-ink-700 bg-ink-900 ${className}`}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-ink-700 px-4 py-2.5">
        <h2 id={id} className="text-sm font-semibold tracking-wide text-ink-100 uppercase">
          {title}
        </h2>
        {actions}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

type Variant = "primary" | "danger" | "ghost" | "outline";
const VARIANT: Record<Variant, string> = {
  primary: "bg-accent text-ink-950 hover:bg-accent/85 border-accent",
  danger: "bg-crit/15 text-crit border-crit/60 hover:bg-crit/25",
  outline: "bg-transparent text-ink-100 border-ink-600 hover:bg-ink-800",
  ghost: "bg-transparent text-ink-300 border-transparent hover:bg-ink-800 hover:text-ink-100",
};

export function Button({ variant = "outline", className = "", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant }) {
  return (
    <button
      type="button"
      {...props}
      className={`inline-flex items-center justify-center gap-1.5 rounded border px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${VARIANT[variant]} ${className}`}
    />
  );
}
