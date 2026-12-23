// Open and past alerts from GET /alerts, re-fetched whenever the live stream
// reports a new alerts version (anything changed), after reconnecting, and
// after this console acknowledges something.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { AlertsResponse } from "../api/types";

export function useAlerts(token: string, version: number | undefined, connectedEpoch: number) {
  const [data, setData] = useState<AlertsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    api
      .alerts(token)
      .then((d) => {
        if (!cancelled) {
          setData(d);
          setError(null);
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not load alerts");
      });
    return () => {
      cancelled = true;
    };
  }, [token, version, connectedEpoch, nonce]);

  const refresh = useCallback(() => setNonce((n) => n + 1), []);
  return { data, error, refresh };
}
