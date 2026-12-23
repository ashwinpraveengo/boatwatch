// WebSocket connection to WS /live with authentication, bounded exponential
// backoff and a heartbeat watchdog.
//
// The server pushes a complete state snapshot every 250 ms. If nothing arrives
// for STALL_MS, the connection is treated as dead (it may be half-open, e.g.
// a cable pulled) and is closed and re-opened. Because every message is a full
// snapshot, the first message after reconnecting resynchronises everything.

import { useEffect, useRef, useState } from "react";
import type { StateMessage } from "../api/types";
import type { LinkStatus } from "../lib/trust";

const STALL_MS = 3000;
const BACKOFF_MIN_MS = 500;
const BACKOFF_MAX_MS = 8000;
const AUTH_FAILED = 4401;

export interface LiveSnapshot {
  message: StateMessage;
  receivedAt: number; // performance.now() when it arrived, for client-side ageing
}

export interface LiveConnection {
  status: LinkStatus;
  snapshot: LiveSnapshot | null;
  attempt: number;
  lastMessageAt: number | null; // performance.now()
  connectedEpoch: number; // increments on every successful (re)connection
}

export function backoffDelay(attempt: number, random: () => number = Math.random): number {
  const base = Math.min(BACKOFF_MAX_MS, BACKOFF_MIN_MS * 2 ** Math.max(0, attempt - 1));
  return base + Math.floor(random() * 250); // jitter avoids reconnect stampedes
}

function liveUrl(): string {
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${window.location.host}/live`;
}

export function useLive(token: string | null, onAuthFailure: () => void): LiveConnection {
  const [state, setState] = useState<LiveConnection>({
    status: "connecting",
    snapshot: null,
    attempt: 0,
    lastMessageAt: null,
    connectedEpoch: 0,
  });
  // Keep the latest callback in a ref so the effect below does not restart
  // (and drop the socket) every time the parent re-renders.
  const authFailureRef = useRef(onAuthFailure);
  useEffect(() => {
    authFailureRef.current = onAuthFailure;
  }, [onAuthFailure]);

  useEffect(() => {
    if (!token) return;
    let ws: WebSocket | null = null;
    let retryTimer: number | undefined;
    let attempt = 0;
    let lastMessage = 0;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      ws = new WebSocket(liveUrl());
      ws.onopen = () => {
        // Restart the stall clock: the previous connection's last message is
        // old, and the watchdog must not kill this socket before "hello".
        lastMessage = performance.now();
        ws?.send(JSON.stringify({ type: "auth", token }));
      };
      ws.onmessage = (event: MessageEvent<string>) => {
        lastMessage = performance.now();
        let message: { type?: string };
        try {
          message = JSON.parse(event.data) as { type?: string };
        } catch {
          return;
        }
        if (message.type === "hello") {
          attempt = 0;
          setState((s) => ({ ...s, status: "live", attempt: 0, lastMessageAt: lastMessage, connectedEpoch: s.connectedEpoch + 1 }));
        } else if (message.type === "state") {
          const snapshot = { message: message as StateMessage, receivedAt: lastMessage };
          setState((s) => ({ ...s, status: "live", snapshot, lastMessageAt: lastMessage }));
        }
      };
      ws.onclose = (event) => {
        ws = null;
        if (disposed) return;
        if (event.code === AUTH_FAILED) {
          authFailureRef.current();
          return;
        }
        attempt += 1;
        setState((s) => ({ ...s, status: attempt > 3 ? "offline" : "reconnecting", attempt }));
        retryTimer = window.setTimeout(connect, backoffDelay(attempt));
      };
    };

    // Heartbeat watchdog: a silent socket is a dead socket.
    const watchdog = window.setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN && lastMessage && performance.now() - lastMessage > STALL_MS) {
        setState((s) => ({ ...s, status: "reconnecting" }));
        ws.close();
      }
    }, 1000);

    connect();
    return () => {
      disposed = true;
      window.clearInterval(watchdog);
      window.clearTimeout(retryTimer);
      ws?.close();
    };
  }, [token]);

  return state;
}
