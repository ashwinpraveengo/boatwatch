import { defineConfig, devices } from "@playwright/test";

// Runs against a live stack. scripts/e2e.sh starts an isolated one
// (compose project "boatwatch-e2e" on port 8091) so the demo database is
// never touched, then removes it afterwards.
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1, // tests share one simulated boat
  reporter: [["list"]],
  use: {
    baseURL: process.env.BOATWATCH_URL ?? "http://127.0.0.1:8091",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 1000 } } }],
});
