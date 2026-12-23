import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { alertFixture, sensorFixture } from "../test-fixtures";
import { AlertsPanel } from "./AlertsPanel";
import { SensorCard } from "./SensorCard";

function card(overrides: Parameters<typeof sensorFixture>[0], link: "live" | "reconnecting" = "live", elapsedS = 0) {
  return render(
    <SensorCard sensor={sensorFixture(overrides)} link={link} elapsedS={elapsedS} series={null} seriesError={null} serverNowMs={0} />,
  );
}

describe("SensorCard", () => {
  it("labels a healthy, connected value as current", () => {
    card({});
    expect(screen.getByText("LIVE")).toBeInTheDocument();
    expect(screen.getByText("Current value")).toBeInTheDocument();
    expect(screen.getByText("13.051234")).toBeInTheDocument();
  });

  it("labels a frozen value as last known, not live", () => {
    card({ state: "frozen", trusted: false, explanation: "Motion values identical for 20 consecutive readings" });
    expect(screen.getByText("FROZEN · DO NOT TRUST")).toBeInTheDocument();
    expect(screen.getByText(/Last known value · not live/)).toBeInTheDocument();
  });

  it("keeps ageing the value while disconnected and stops vouching for it", () => {
    card({}, "reconnecting", 12);
    expect(screen.getByText("UNVERIFIED")).toBeInTheDocument();
    expect(screen.getByText("12 s")).toBeInTheDocument(); // 0.4 s at send time + 12 s since
    expect(screen.queryByText("Current value")).not.toBeInTheDocument();
  });
});

describe("AlertsPanel", () => {
  const data = { server_time: "", open: [alertFixture()], past: [], unacknowledged: 1 };

  it("lets an operator acknowledge and says it does not clear the fault", () => {
    render(<AlertsPanel token="t" role="operator" data={data} error={null} nowMs={0} onChanged={() => {}} />);
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeEnabled();
    expect(screen.getByText("Acknowledging does not clear the fault.")).toBeInTheDocument();
  });

  it("shows viewers why they cannot acknowledge (the server enforces it too)", () => {
    render(<AlertsPanel token="t" role="viewer" data={data} error={null} nowMs={0} onChanged={() => {}} />);
    const button = screen.getByRole("button", { name: "Acknowledge" });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(/Operator role required/);
  });

  it("shows acknowledged and recovered as separate facts", () => {
    const past = alertFixture({ fault_active: false, resolved_at: "2026-12-23T10:01:00Z", acknowledged: true, acknowledged_by: "operator", acknowledged_at: "2026-12-23T10:00:30Z" });
    render(<AlertsPanel token="t" role="operator" data={{ ...data, open: [past] }} error={null} nowMs={0} onChanged={() => {}} />);
    expect(screen.getByText(/Recovered 10:01:00 UTC/)).toBeInTheDocument();
    expect(screen.getByText(/Ack: operator 10:00:30 UTC/)).toBeInTheDocument();
  });
});
