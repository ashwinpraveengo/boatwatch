import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLive } from "./useLive";

// Minimal stand-in for the browser WebSocket: the test drives open/message/close.
const socket = (i: number): FakeSocket => {
  const s = FakeSocket.all[i];
  if (!s) throw new Error(`socket ${i} was never created`);
  return s;
};

class FakeSocket {
  static OPEN = 1;
  static all: FakeSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  closed = false;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(text: string) {
    this.sent.push(text);
  }
  close() {
    this.closed = true;
  }
  open() {
    this.readyState = FakeSocket.OPEN;
    this.onopen?.();
  }
  message(body: object) {
    this.onmessage?.({ data: JSON.stringify(body) });
  }
  serverClose(code = 1006) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
}

describe("useLive", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "performance"] });
    vi.advanceTimersByTime(60_000); // fake performance.now() starts at 0, which the hook reads as "no message yet"
    FakeSocket.all = [];
    vi.stubGlobal("WebSocket", FakeSocket);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("authenticates with the first message and goes live on hello", () => {
    const { result } = renderHook(() => useLive("tok", () => {}));
    act(() => socket(0).open());
    expect(JSON.parse(socket(0).sent[0] ?? "null")).toEqual({ type: "auth", token: "tok" });
    act(() => socket(0).message({ type: "hello" }));
    expect(result.current.status).toBe("live");
  });

  it("does not kill a fresh connection before its hello arrives (regression)", () => {
    const { result } = renderHook(() => useLive("tok", () => {}));
    const first = socket(0);
    act(() => {
      first.open();
      first.message({ type: "hello" });
    });
    // The server goes quiet: after > 3 s the watchdog closes the stalled socket.
    act(() => vi.advanceTimersByTime(4000));
    expect(first.closed).toBe(true);
    act(() => first.serverClose());
    expect(result.current.status).toBe("reconnecting");
    // Reconnect after the backoff; the new socket opens but hello is not there yet.
    act(() => vi.advanceTimersByTime(800));
    const second = socket(1);
    act(() => second.open());
    act(() => vi.advanceTimersByTime(1000)); // a watchdog tick lands before hello
    expect(second.closed).toBe(false);
    act(() => second.message({ type: "hello" }));
    expect(result.current.status).toBe("live");
  });

  it("signs out instead of retrying when the server rejects the token", () => {
    const onAuthFailure = vi.fn();
    renderHook(() => useLive("bad", onAuthFailure));
    act(() => socket(0).serverClose(4401));
    act(() => vi.advanceTimersByTime(10_000));
    expect(onAuthFailure).toHaveBeenCalledTimes(1);
    expect(FakeSocket.all).toHaveLength(1);
  });
});
