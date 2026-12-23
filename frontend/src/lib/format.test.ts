import { describe, expect, it } from "vitest";
import { backoffDelay } from "../hooks/useLive";
import { decimalsFor, formatAge, formatUtcTime, formatValue } from "./format";

describe("format", () => {
  it("formats ages readably", () => {
    expect(formatAge(null)).toBe("—");
    expect(formatAge(-0.2)).toBe("0.0 s");
    expect(formatAge(3.27)).toBe("3.3 s");
    expect(formatAge(42.9)).toBe("42 s");
    expect(formatAge(125)).toBe("2 min 5 s");
    expect(formatAge(7300)).toBe("2 h 1 min");
  });

  it("shows values at the sensor's own resolution", () => {
    expect(decimalsFor(1e-6)).toBe(6);
    expect(decimalsFor(0.01)).toBe(2);
    expect(decimalsFor(1)).toBe(0);
    expect(formatValue(13.0512346, 1e-6)).toBe("13.051235");
    expect(formatValue(undefined, 0.1)).toBe("—");
  });

  it("shows times in UTC", () => {
    expect(formatUtcTime("2026-12-23T10:00:05.123Z", true)).toBe("10:00:05.123 UTC");
    expect(formatUtcTime(null)).toBe("—");
  });
});

describe("reconnect backoff", () => {
  it("grows exponentially and is capped", () => {
    const noJitter = () => 0;
    expect([1, 2, 3, 4, 5, 6, 10].map((a) => backoffDelay(a, noJitter))).toEqual([500, 1000, 2000, 4000, 8000, 8000, 8000]);
    expect(backoffDelay(1, () => 0.999)).toBeLessThan(750);
  });
});
