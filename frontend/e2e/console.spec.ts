import { execFileSync } from "node:child_process";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const PASSWORDS = { viewer: "viewer-demo", operator: "operator-demo" } as const;
const PROJECT = process.env.E2E_COMPOSE_PROJECT ?? "boatwatch-e2e";

async function token(request: APIRequestContext, role: keyof typeof PASSWORDS): Promise<string> {
  const r = await request.post("/auth/login", { data: { username: role, password: PASSWORDS[role] } });
  expect(r.ok()).toBeTruthy();
  return ((await r.json()) as { access_token: string }).access_token;
}

async function login(page: Page, role: keyof typeof PASSWORDS) {
  await page.goto("/");
  await page.getByLabel("Username").fill(role);
  await page.getByLabel("Password").fill(PASSWORDS[role]);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "BoatWatch" })).toBeVisible();
}

const card = (page: Page, name: string) => page.getByRole("article", { name });

/** Watch for anything that would break the offline promise or look broken. */
function guard(page: Page) {
  const problems: string[] = [];
  page.on("console", (m) => m.type() === "error" && problems.push(`console: ${m.text()}`));
  page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
  page.on("request", (r) => {
    const host = new URL(r.url()).hostname;
    if (host !== "127.0.0.1" && host !== "localhost") problems.push(`external request: ${r.url()}`);
  });
  return problems;
}

test.beforeEach(async ({ request }) => {
  // Start every test from a clean, fault-free boat with all sensors live.
  const t = await token(request, "operator");
  await request.post("/simulator/faults", { data: { action: "reset" }, headers: { Authorization: `Bearer ${t}` } });
  await expect
    .poll(async () => {
      const r = await request.get("/sensors", { headers: { Authorization: `Bearer ${t}` } });
      const body = (await r.json()) as { sensors: { state: string }[] };
      return body.sensors.map((s) => s.state).join(",");
    }, { timeout: 30_000 })
    .toBe("healthy,healthy,healthy");
});

test("bad login is refused clearly", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Enter both a username and a password.");
  await page.getByLabel("Username").fill("operator");
  await page.getByLabel("Password").fill("wrong");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("Invalid username or password.");
});

test("normal operation: every sensor live, nothing loaded from outside", async ({ page }) => {
  const problems = guard(page);
  await login(page, "viewer");
  await expect(page.getByText("All 3 sensors live and trustworthy")).toBeVisible();
  for (const name of ["GPS", "Battery", "Motion"]) {
    await expect(card(page, name).getByText("LIVE", { exact: true })).toBeVisible();
    await expect(card(page, name).getByText("Current value")).toBeVisible();
  }
  await expect(page.getByRole("img", { name: /Motion history chart/ }).locator("svg path").first()).toBeVisible();
  await page.waitForTimeout(2000); // let a few live updates arrive
  expect(problems).toEqual([]);
});

test("viewer can look but not act, even by calling the API directly", async ({ page, request }) => {
  await login(page, "viewer");
  await expect(page.getByRole("button", { name: "Make silent GPS" })).toBeDisabled();
  await expect(page.getByText(/Operator role required\. Viewers can see which faults/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Audit log" })).toHaveCount(0);

  const viewer = await token(request, "viewer");
  const ack = await request.post("/alerts/1/acknowledge", { headers: { Authorization: `Bearer ${viewer}` } });
  expect(ack.status()).toBe(403);
  expect(((await ack.json()) as { detail: string }).detail).toContain("Operators only");
  const fault = await request.post("/simulator/faults", {
    data: { action: "start", fault: "silent", sensor: "gps" },
    headers: { Authorization: `Bearer ${viewer}` },
  });
  expect(fault.status()).toBe(403);
});

test("silent sensor: alert, acknowledge (fault stays active), recover", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("button", { name: "Make silent GPS" }).click();
  const gps = card(page, "GPS");
  await expect(gps.getByText("NOT LIVE · SILENT")).toBeVisible({ timeout: 10_000 });
  await expect(gps.getByText(/Last known value · not live/)).toBeVisible();
  await expect(card(page, "Battery").getByText("LIVE", { exact: true })).toBeVisible(); // others unaffected

  const alert = page.getByRole("listitem").filter({ hasText: "GPS: Sensor silent" }).first();
  await expect(alert).toBeVisible();
  await alert.getByRole("button", { name: "Acknowledge" }).click();
  await expect(alert.getByText(/Ack: operator/)).toBeVisible();
  await expect(alert.getByText("Fault active")).toBeVisible(); // acknowledged is not fixed

  await page.getByRole("button", { name: "Stop silent GPS" }).click();
  await expect(gps.getByText("LIVE", { exact: true })).toBeVisible({ timeout: 15_000 });
  await page.getByRole("tab", { name: /History/ }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "GPS: Sensor silent" }).first().getByText(/Recovered/)).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("cell", { name: "alert.acknowledge" }).first()).toBeVisible(); // audited
});

test("frozen motion: fresh timestamps but flagged, then recovers", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("button", { name: "Make frozen Motion" }).click();
  const motion = card(page, "Motion");
  await expect(motion.getByText("FROZEN · DO NOT TRUST")).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("listitem").filter({ hasText: "Motion: Value frozen" }).first()).toBeVisible();
  await page.getByRole("button", { name: "Stop frozen Motion" }).click();
  await expect(motion.getByText("LIVE", { exact: true })).toBeVisible({ timeout: 10_000 });
});

test("link drop: all silent, then old readings arrive late and are filed as history", async ({ page }) => {
  await login(page, "operator");
  await page.getByRole("button", { name: "Drop radio link" }).click();
  for (const name of ["GPS", "Battery", "Motion"]) {
    await expect(card(page, name).getByText("NOT LIVE · SILENT")).toBeVisible({ timeout: 10_000 });
  }
  await expect(page.getByText(/Buffered on boat: [1-9]\d* readings/)).toBeVisible();
  await page.waitForTimeout(6000); // build up a backlog
  await page.getByRole("button", { name: /Restore link/ }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Old readings arriving" }).first()).toBeVisible({ timeout: 15_000 });
  for (const name of ["GPS", "Battery", "Motion"]) {
    await expect(card(page, name).getByText("LIVE", { exact: true })).toBeVisible({ timeout: 20_000 });
  }
  await expect(page.getByText("backfilled (arrived late)").first()).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText(/duplicates ignored/).first()).toBeVisible();
});

test("reload keeps the session; losing the server marks everything unverified, then resyncs", async ({ page }) => {
  await login(page, "operator");
  await page.reload();
  await expect(page.getByText("All 3 sensors live and trustworthy")).toBeVisible();

  execFileSync("docker", ["compose", "-p", PROJECT, "stop", "api"], { stdio: "ignore" });
  try {
    await expect(page.getByText("Connection to the BoatWatch server lost")).toBeVisible({ timeout: 10_000 });
    await expect(card(page, "GPS").getByText("UNVERIFIED")).toBeVisible();
    await expect(page.getByText("LIVE", { exact: true })).toHaveCount(0);
  } finally {
    execFileSync("docker", ["compose", "-p", PROJECT, "start", "api"], { stdio: "ignore" });
  }
  await expect(page.getByText("Connection to the BoatWatch server lost")).toBeHidden({ timeout: 60_000 });
  await expect(page.getByText("All 3 sensors live and trustworthy")).toBeVisible({ timeout: 60_000 });
});

test("bad fault input gets a clear message from the API", async ({ request }) => {
  const t = await token(request, "operator");
  const r = await request.post("/simulator/faults", {
    data: { action: "start", fault: "frozen", sensor: "radar" },
    headers: { Authorization: `Bearer ${t}` },
  });
  expect(r.status()).toBe(422);
  expect(((await r.json()) as { detail: string }).detail).toContain("sensor");
});

test("usable on a narrow screen without sideways scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page, "operator");
  await expect(card(page, "Motion")).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("no serious accessibility violations", async ({ page }) => {
  await page.goto("/");
  const loginScan = await new AxeBuilder({ page }).analyze();
  await login(page, "operator");
  await expect(card(page, "GPS")).toBeVisible();
  const consoleScan = await new AxeBuilder({ page }).analyze();
  const serious = [...loginScan.violations, ...consoleScan.violations].filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.nodes.length} node(s) - ${v.help}`)).toEqual([]);
});
