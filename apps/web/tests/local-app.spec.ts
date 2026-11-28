import { test, expect } from "@playwright/test";

const token = "browser-test-only-control-token-not-for-production";
const privatePath = `/#token=${token}`;

test("real service, independent replay, operator controls and local analysis", async ({ page, context, request }) => {
  const pageErrors: string[] = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  await page.goto(privatePath);
  await expect(page.getByRole("heading", { name: "Portfolio overview" })).toBeVisible();
  await expect(page.getByText("Local engine connected", { exact: true })).toBeVisible();
  await expect(page.getByText("SIMULATED", { exact: true })).toBeVisible();
  await expect(page.getByText("SYNTHETIC", { exact: true })).toBeVisible();
  expect(new URL(page.url()).hash).toBe("");
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length }))).toEqual({ local: 0, session: 0 });

  await page.getByRole("button", { name: "Run replay", exact: true }).click();
  await expect.poll(async () => (await (await request.get("/api/snapshot")).json()).replay.cursor).toBeGreaterThan(8);
  const beforeClose = (await (await request.get("/api/snapshot")).json()).replay.cursor;
  await page.close();
  await expect.poll(async () => (await (await request.get("/api/snapshot")).json()).replay.cursor).toBeGreaterThan(beforeClose + 8);

  const reopened = await context.newPage();
  reopened.on("pageerror", error => pageErrors.push(error.message));
  await reopened.goto(privatePath);
  await reopened.getByRole("button", { name: "Pause replay", exact: true }).click();
  await expect.poll(async () => (await (await request.get("/api/snapshot")).json()).replay.running).toBe(false);
  await reopened.getByRole("button", { name: "Pause strategies", exact: true }).click();
  await expect.poll(async () => (await (await request.get("/api/snapshot")).json()).gate.paused_strategies).toBe(true);
  expect((await (await request.get("/api/snapshot")).json()).gate.operator_stop).toBe(false);
  await reopened.getByRole("button", { name: "Stop new orders", exact: true }).click();
  await expect.poll(async () => (await (await request.get("/api/snapshot")).json()).gate.operator_stop).toBe(true);
  await expect(reopened.getByRole("button", { name: "Resume reductions only" })).toBeVisible();

  await reopened.getByRole("button", { name: "Research", exact: true }).click();
  await reopened.getByRole("button", { name: "Summarize observed data" }).click();
  await expect(reopened.getByText("succeeded", { exact: true })).toBeVisible({ timeout: 15_000 });
  const research = await (await request.get("/api/research")).json();
  expect(research.jobs[0].result.execution_authority).toBe("NONE");
  expect(research.jobs[0].result.rows).toBeGreaterThan(0);
  expect((await (await request.get("/api/snapshot")).json()).gate.operator_stop).toBe(true);

  await reopened.getByRole("button", { name: "Backtests", exact: true }).click();
  await reopened.getByRole("button", { name: "Run isolated verification" }).click();
  await expect(reopened.getByText("succeeded", { exact: true })).toBeVisible({ timeout: 30_000 });
  const backtests = await (await request.get("/api/backtests")).json();
  expect(backtests.runs[0].result.done).toBe(true);
  expect(backtests.runs[0].result.fill_count).toBeGreaterThan(0);
  expect(backtests.runs[0].result.manifest.source_content_hash).toBeTruthy();
  await reopened.setViewportSize({ width: 390, height: 844 });
  await expect(reopened.getByRole("heading", { name: "Backtests", exact: true })).toBeVisible();
  expect(await reopened.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  expect(pageErrors).toEqual([]);
});

test("missing token locks mutations and a failed connection is visibly stale", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("Controls are locked for this browser session.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Stop new orders", exact: true })).toBeDisabled();
  await page.route("**/api/snapshot", route => route.abort());
  await expect(page.getByText(/Displayed values may be stale/)).toBeVisible({ timeout: 12_000 });
  await expect(page.getByRole("button", { name: "Advance 100 events" })).toBeDisabled();
});
