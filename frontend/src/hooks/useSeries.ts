// History for one sensor's chart: fetched from the API, then extended with
// live values. Re-fetched when the server reports that old data was filed into
// the past (history_rev changed, e.g. a backlog replay) and after reconnecting.

import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Sensor } from "../api/types";
import { appendLive, fromHistory, type Series } from "../lib/series";

export const WINDOW_S = 120;
const POINTS = 240;
const REFETCH_DEBOUNCE_MS = 1000;

export function useSeries(token: string, sensor: Sensor | undefined, connectedEpoch: number, serverNowMs: number) {
  const [series, setSeries] = useState<Series | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The effects below need the newest sensor object without re-running for
  // every 250 ms snapshot; this effect is declared first, so it runs first.
  const sensorRef = useRef(sensor);
  useEffect(() => {
    sensorRef.current = sensor;
  });
  const sensorId = sensor?.id;
  const historyRev = sensor?.history_rev ?? 0;

  useEffect(() => {
    if (!sensorId) return;
    let cancelled = false;
    const timer = window.setTimeout(
      async () => {
        try {
          const history = await api.history(token, sensorId, WINDOW_S, POINTS);
          const current = sensorRef.current;
          if (!cancelled && current) {
            setSeries(fromHistory(history, current));
            setError(null);
          }
        } catch (e) {
          if (!cancelled) setError(e instanceof Error ? e.message : "Could not load history");
        }
      },
      historyRev === 0 ? 0 : REFETCH_DEBOUNCE_MS,
    );
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [token, sensorId, historyRev, connectedEpoch]);

  // Extend with the live value carried by each state message.
  const latestRecordedAt = sensor?.latest?.recorded_at;
  useEffect(() => {
    const current = sensorRef.current;
    if (!current || !latestRecordedAt) return;
    setSeries((s) => (s ? appendLive(s, current, WINDOW_S * 1000, serverNowMs) : s));
    // serverNowMs is deliberately not a dependency: trimming happens on append.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [latestRecordedAt]);

  return { series, error };
}
