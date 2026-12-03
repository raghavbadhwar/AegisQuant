import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";

const weekly = "Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly";

async function openWorkspace(page: Page) {
  await page.getByRole("navigation").getByRole("button", { name: "Research workspace" }).click();
  await expect(page.getByRole("heading", { name: "Research workspace", exact: true })).toBeVisible();
}

async function preparePlan(page: Page) {
  const planned = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/v1/workspace/plan" && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Prepare plan" }).click();
  const planResponse = await planned;
  expect(planResponse.ok(), `Preparing the plan returned HTTP ${planResponse.status()}`).toBeTruthy();
  return { plan: await planResponse.json(), submitted: planResponse.request().postDataJSON() };
}

async function executePlan(page: Page, expectedSpec: unknown) {
  await expect(page.getByRole("heading", { name: "Execution plan" })).toBeVisible();
  const execute = page.getByRole("button", { name: "Run paper backtest" });
  await expect(execute).toBeEnabled();

  const execution = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/v1/workspace/runs" && response.request().method() === "POST",
  );
  await execute.click();
  const runResponse = await execution;
  expect(runResponse.ok(), `Executing the plan returned HTTP ${runResponse.status()}`).toBeTruthy();
  const run: {
    summary: { run_id: string; spec: unknown };
    series: { portfolio_nav: number; benchmark_nav: number }[];
    fills: { decision_at: string; fill: { filled_at: string } }[];
  } = await runResponse.json();
  expect(run.summary.run_id).toMatch(/^[0-9a-f]{32}$/);
  expect(run.summary.spec).toEqual(expectedSpec);
  expect(run.series.length).toBeGreaterThan(1);
  expect(run.series.every(({ portfolio_nav, benchmark_nav }) =>
    Number.isFinite(portfolio_nav) && Number.isFinite(benchmark_nav),
  )).toBeTruthy();
  expect(run.fills.length).toBeGreaterThan(0);
  for (const row of run.fills) {
    expect(Date.parse(row.fill.filled_at)).toBeGreaterThan(Date.parse(row.decision_at));
  }
  await expect(page.getByRole("heading", { name: "Run detail" })).toBeVisible();
  return { runId: run.summary.run_id, submitted: runResponse.request().postDataJSON() };
}

async function prepareAndRunPrompt(page: Page, prompt: string) {
  await expect(page.getByRole("textbox", { name: "Research request" })).toHaveValue(prompt);
  const { plan, submitted } = await preparePlan(page);
  expect(submitted).toEqual({ prompt });
  expect(plan).toEqual({
    kind: "backtest",
    spec: {
      tickers: ["AAPL", "MSFT"],
      start: "2024-01-01",
      end: "2024-03-31",
      cadence: "weekly",
      cost_multiplier: prompt.endsWith("with doubled costs") ? 2 : 1,
    },
  });
  return (await executePlan(page, plan.spec)).runId;
}

test("runs and reopens a planned paper backtest, then compares a same-period cost challenger", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/");
  await openWorkspace(page);
  await page.getByRole("button", { name: "Use a prompt" }).click();

  const request = page.getByRole("textbox", { name: "Research request" });
  await request.fill(weekly);
  const baseline = await prepareAndRunPrompt(page, weekly);
  await expect(page.getByRole("img", { name: "Run equity chart" })).toBeVisible();
  const observation = page.getByRole("slider", { name: "Chart observation" });
  await observation.press("Home");
  await expect(observation).toHaveValue("0");
  await page.getByRole("button", { name: "Fills", exact: true }).click();
  const fills = page.getByRole("table", { name: "Simulated fills" });
  await expect(fills.locator("tbody tr").first()).toBeVisible();
  await page.getByRole("button", { name: "Provenance", exact: true }).click();
  await expect(page.getByText(baseline, { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Export run JSON" })).toBeVisible();

  await page.getByRole("button", { name: "Doubled-cost backtest" }).click();
  const challenger = await prepareAndRunPrompt(page, `${weekly} with doubled costs`);
  expect(challenger).not.toBe(baseline);

  await page.reload();
  await openWorkspace(page);
  await expect(page.getByRole("heading", { name: "Saved runs" })).toBeVisible();
  const list = await page.request.get("/v1/workspace/runs");
  expect(list.ok(), `Listing saved runs returned HTTP ${list.status()}`).toBeTruthy();
  const saved: { run_id: string }[] = await list.json();
  expect(saved.map((item) => item.run_id)).toEqual(expect.arrayContaining([baseline, challenger]));
  await page.getByRole("button", { name: new RegExp(`^Open run ${baseline}`) }).click();
  await expect(page).toHaveURL((url) => url.searchParams.get("run") === baseline);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Run detail" })).toBeVisible();
  await expect(page.getByRole("img", { name: "Run equity chart" })).toBeVisible();
  await page.getByRole("button", { name: "Fills", exact: true }).click();
  await expect(fills.locator("tbody tr").first()).toBeVisible();
  await page.getByRole("button", { name: "Provenance", exact: true }).click();

  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export run JSON" }).click();
  const exported = await download;
  expect(exported.suggestedFilename()).toBe(`paper-${baseline}.json`);
  const receipt = JSON.parse(await readFile(await exported.path(), "utf8"));
  expect(receipt.summary.run_id).toBe(baseline);
  expect(receipt.summary.result_digest).toMatch(/^[0-9a-f]{64}$/);

  await page.getByRole("combobox", { name: "Baseline run" }).selectOption(baseline);
  await page.getByRole("combobox", { name: "Comparison run" }).selectOption(challenger);
  await expect(page.getByRole("combobox", { name: "Baseline run" }).locator("option:checked")).toContainText(baseline.slice(0, 8));
  await expect(page.getByRole("combobox", { name: "Comparison run" }).locator("option:checked")).toContainText(challenger.slice(0, 8));
  const comparison = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/v1/workspace/comparison",
  );
  await page.getByRole("button", { name: "Compare saved runs" }).click();
  const compared = await comparison;
  expect(compared.ok(), `Comparing saved runs returned HTTP ${compared.status()}`).toBeTruthy();
  await expect(page.getByRole("heading", { name: "Run comparison" })).toBeVisible();
  const result = await compared.json();
  expect(result.previous.run_id).toBe(baseline);
  expect(result.current.run_id).toBe(challenger);
  expect(result.comparison_note).toBeNull();
  expect(result.deltas.total_cost).toBeGreaterThan(0);
  expect(result.deltas.benchmark_return).toBe(0);
  const metrics = page.getByRole("table", { name: "Run comparison metrics" });
  const costDelta = metrics.getByRole("row", { name: /^Execution cost / }).getByRole("cell").last();
  const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  await expect(costDelta).toHaveText(dollars.format(result.deltas.total_cost));
  await expect(page.getByRole("img", { name: "Compared portfolio equity chart" })).toBeVisible();
  const desktopViewport = page.viewportSize()!;
  await page.setViewportSize({ width: 320, height: 720 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  await page.setViewportSize(desktopViewport);

  await page.getByRole("button", { name: "Company dossier" }).click();
  await expect(request).toHaveValue("Research CMPD as of 2025-07-01");
  await page.getByRole("button", { name: "Prepare plan" }).click();
  await expect(page.getByRole("heading", { name: "Research plan" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Run paper backtest" })).toHaveCount(0);
  await page.getByRole("button", { name: "Open company dossier" }).click();
  await expect(page.getByRole("heading", { name: "Company research", exact: true })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Filing vintage" })).toHaveValue("cmpd-amended");
  expect(errors).toEqual([]);
});

test("uses structured backtest settings, puts the equity chart in view, and reuses a saved run", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await openWorkspace(page);
  await expect(page.getByRole("heading", { name: "Backtest settings" })).toBeVisible();

  const spec = {
    tickers: ["AAPL", "NVDA"],
    start: "2024-02-01",
    end: "2024-03-15",
    cadence: "daily",
    cost_multiplier: 2,
  };
  for (const ticker of ["AAPL", "AMZN", "GOOGL", "MSFT", "NVDA"]) {
    await page.getByRole("checkbox", { name: ticker, exact: true }).setChecked(spec.tickers.includes(ticker));
  }
  const start = page.getByLabel("Start date", { exact: true });
  const end = page.getByLabel("End date", { exact: true });
  const cadence = page.getByRole("combobox", { name: "Rebalance cadence" });
  const costs = page.getByRole("combobox", { name: "Execution costs" });
  await start.fill(spec.start);
  await end.fill(spec.end);
  await cadence.selectOption(spec.cadence);
  await costs.selectOption(String(spec.cost_multiplier));

  const prepared = await preparePlan(page);
  expect(prepared.submitted).toEqual({ spec });
  expect(prepared.plan).toEqual({ kind: "backtest", spec });
  const { runId, submitted } = await executePlan(page, spec);
  expect(submitted).toEqual({ spec, operation_id: expect.any(String) });
  expect(submitted.operation_id).toBeTruthy();

  await page.evaluate(() => window.scrollTo(0, 0));
  const chart = page.getByRole("img", { name: "Run equity chart" });
  await expect(chart).toBeInViewport({ ratio: 0.5 });
  const observation = page.getByRole("slider", { name: "Chart observation" });
  await expect(observation).not.toHaveValue("0");
  await chart.hover({ position: { x: 1, y: 15 } });
  await expect(observation).toHaveValue("0");

  await page.getByRole("button", { name: "Drawdown", exact: true }).click();
  await expect(page.getByRole("img", { name: "Run drawdown chart" })).toBeVisible();
  await page.getByText("Drawdown observations", { exact: true }).click();
  const drawdown = page.getByRole("table", { name: "Drawdown observations" });
  const firstBenchmarkDrawdown = drawdown.locator("tbody tr").first().getByRole("cell").last();
  await expect(firstBenchmarkDrawdown).toHaveText(/^-?\d+(\.\d+)?%$/);
  expect(Number((await firstBenchmarkDrawdown.innerText()).replace("%", ""))).toBeLessThanOrEqual(0);

  await page.reload();
  await expect(page.getByRole("heading", { name: "Saved runs" })).toBeVisible();
  const search = page.getByLabel("Search saved runs", { exact: true });
  const savedRun = page.getByRole("button", { name: new RegExp(`^Open run ${runId}`) });
  await search.fill("unmatched saved run");
  await expect(savedRun).toHaveCount(0);
  await search.fill("NVDA");
  await expect(savedRun).toBeVisible();
  await savedRun.click();
  await expect(page).toHaveURL((url) => url.searchParams.get("run") === runId);
  await expect(page.getByRole("heading", { name: "Run detail" })).toBeVisible();

  await page.getByRole("checkbox", { name: "MSFT", exact: true }).check();
  await end.fill("2024-03-01");
  await cadence.selectOption("weekly");
  await costs.selectOption("1");
  await page.getByRole("button", { name: "Use run settings" }).click();
  await expect(page.getByRole("checkbox", { name: "AAPL", exact: true })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "MSFT", exact: true })).not.toBeChecked();
  await expect(page.getByRole("checkbox", { name: "NVDA", exact: true })).toBeChecked();
  await expect(start).toHaveValue(spec.start);
  await expect(end).toHaveValue(spec.end);
  await expect(cadence).toHaveValue(spec.cadence);
  await expect(costs).toHaveValue(String(spec.cost_multiplier));
  expect((await preparePlan(page)).submitted).toEqual({ spec });
});
