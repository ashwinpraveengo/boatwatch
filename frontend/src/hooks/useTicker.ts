import { useEffect, useState } from "react";

/** Re-render every `intervalMs` so displayed ages keep increasing even when
 * no new data arrives (for example while the connection is down). */
export function useTicker(intervalMs: number): number {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(performance.now()), intervalMs);
    return () => window.clearInterval(id);
  }, [intervalMs]);
  return now;
}
