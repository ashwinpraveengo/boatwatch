import { describe, expect, it } from "vitest";
import { sensorFixture } from "../test-fixtures";
import { overallVerdict, sensorVerdict } from "./trust";

describe("sensorVerdict", () => {
  it("is live only when healthy, connected and fresh", () => {
    expect(sensorVerdict(sensorFixture(), "live", 0.4)).toMatchObject({ level: "ok", label: "LIVE", live: true });
  });

  it("never shows a value as live while the server link is down", () => {
    for (const link of ["connecting", "reconnecting", "offline"] as const) {
      const v = sensorVerdict(sensorFixture(), link, 0.4);
      expect(v.live).toBe(false);
      expect(v.label).toBe("UNVERIFIED");
    }
  });

  it("stops calling a healthy value live once it ages past the silence limit", () => {
    // e.g. updates stopped arriving but the socket has not been declared dead yet
    expect(sensorVerdict(sensorFixture(), "live", 3.5)).toMatchObject({ level: "unknown", live: false });
  });

  it("marks frozen data as untrustworthy even though its timestamps are fresh", () => {
    const v = sensorVerdict(sensorFixture({ state: "frozen", trusted: false }), "live", 0.1);
    expect(v).toMatchObject({ level: "crit", live: false });
    expect(v.label).toContain("FROZEN");
  });

  it("distinguishes silent (critical) from late data (warning)", () => {
    expect(sensorVerdict(sensorFixture({ state: "silent" }), "live", 9).level).toBe("crit");
    expect(sensorVerdict(sensorFixture({ state: "delayed" }), "live", 0.2).level).toBe("warn");
  });
});

describe("overallVerdict", () => {
  it("summarises the worst state", () => {
    const ok = sensorFixture();
    expect(overallVerdict([ok, ok, ok], "live")).toEqual({ level: "ok", text: "All 3 sensors live and trustworthy" });
    expect(overallVerdict([ok, sensorFixture({ state: "frozen" }), ok], "live").level).toBe("crit");
    expect(overallVerdict([ok, ok, ok], "reconnecting").level).toBe("unknown");
  });
});
