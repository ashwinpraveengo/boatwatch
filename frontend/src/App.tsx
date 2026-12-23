// Session handling. The access token lives in sessionStorage: it survives a
// page reload but is gone when the tab closes, and it is never put in a URL.
// The role shown here is for display only; the server checks it on every call.

import { useCallback, useEffect, useState } from "react";
import { api, setUnauthorizedHandler } from "./api/client";
import type { LoginResponse, User } from "./api/types";
import { Console } from "./components/Console";
import { LoginPage } from "./components/LoginPage";

const KEY = "boatwatch.session";

interface Session {
  token: string;
  user: User;
}

function loadSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

function saveSession(session: Session | null): void {
  try {
    if (session) sessionStorage.setItem(KEY, JSON.stringify(session));
    else sessionStorage.removeItem(KEY);
  } catch {
    // Storage unavailable (private mode): the session simply lasts until reload.
  }
}

export default function App() {
  const [session, setSession] = useState<Session | null>(loadSession);
  const [notice, setNotice] = useState<string | null>(null);

  const end = useCallback((message: string | null) => {
    saveSession(null);
    setSession(null);
    setNotice(message);
  }, []);
  const expire = useCallback(() => end("Your session has expired. Please sign in again."), [end]);

  useEffect(() => setUnauthorizedHandler(expire), [expire]);

  // After a reload, confirm the stored token is still valid (and the role current).
  const token = session?.token;
  useEffect(() => {
    if (!token) return;
    api
      .me(token)
      .then((user) => setSession((s) => (s && s.token === token ? { token, user } : s)))
      .catch(() => {});
  }, [token]);

  if (!session) {
    return (
      <LoginPage
        notice={notice}
        onLogin={(r: LoginResponse) => {
          const s = { token: r.access_token, user: r.user };
          saveSession(s);
          setNotice(null);
          setSession(s);
        }}
      />
    );
  }
  return <Console token={session.token} user={session.user} onLogout={() => end(null)} onSessionExpired={expire} />;
}
