import { useState, type FormEvent } from "react";
import { Anchor, LoaderCircle } from "lucide-react";
import { api, ApiError } from "../api/client";
import type { LoginResponse } from "../api/types";
import { Button } from "./ui";

const DEMO = [
  { username: "viewer", password: "viewer-demo", note: "can look" },
  { username: "operator", password: "operator-demo", note: "can also acknowledge alerts and inject faults" },
];

export function LoginPage({ onLogin, notice }: { onLogin: (r: LoginResponse) => void; notice?: string | null }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError("Enter both a username and a password.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onLogin(await api.login(username.trim(), password));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex items-center gap-3">
          <Anchor aria-hidden="true" className="h-8 w-8 text-accent" />
          <div>
            <h1 className="text-2xl font-bold tracking-tight">BoatWatch</h1>
            <p className="text-sm text-ink-300">Unmanned boat sensor health console</p>
          </div>
        </div>
        <form onSubmit={submit} noValidate className="space-y-4 rounded-lg border border-ink-700 bg-ink-900 p-5" aria-labelledby="signin-heading">
          <h2 id="signin-heading" className="text-base font-semibold">
            Sign in
          </h2>
          {notice && <p className="rounded border border-warn/50 bg-warn/10 px-3 py-2 text-sm text-warn">{notice}</p>}
          <div className="space-y-1">
            <label htmlFor="username" className="block text-sm text-ink-300">
              Username
            </label>
            <input
              id="username"
              name="username"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded border border-ink-600 bg-ink-950 px-3 py-2 text-ink-100 focus:border-accent"
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="password" className="block text-sm text-ink-300">
              Password
            </label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded border border-ink-600 bg-ink-950 px-3 py-2 text-ink-100 focus:border-accent"
            />
          </div>
          <p role="alert" className="min-h-5 text-sm text-crit">
            {error ?? ""}
          </p>
          <Button type="submit" variant="primary" disabled={busy} className="w-full py-2">
            {busy && <LoaderCircle aria-hidden="true" className="h-4 w-4 animate-spin" />}
            {busy ? "Signing in…" : "Sign in"}
          </Button>
        </form>
        <section aria-labelledby="demo-heading" className="mt-4 rounded-lg border border-dashed border-ink-600 p-4 text-sm">
          <h2 id="demo-heading" className="mb-2 text-xs font-semibold tracking-wide text-ink-300 uppercase">
            Demo accounts (evaluation build only)
          </h2>
          <ul className="space-y-2">
            {DEMO.map((d) => (
              <li key={d.username} className="flex items-center justify-between gap-2">
                <span>
                  <span className="num">{d.username}</span> / <span className="num">{d.password}</span>
                  <span className="block text-xs text-ink-400">{d.note}</span>
                </span>
                <Button
                  variant="ghost"
                  onClick={() => {
                    setUsername(d.username);
                    setPassword(d.password);
                  }}
                  aria-label={`Fill in the ${d.username} demo account`}
                >
                  Use
                </Button>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-ink-400">Defaults from the README; change them with BOATWATCH_DEMO_* settings.</p>
        </section>
      </div>
    </main>
  );
}
