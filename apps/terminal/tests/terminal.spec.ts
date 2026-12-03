import { expect, test, type Locator, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";

async function selectDisplayedOption(select: Locator, text: string) {
  const option = select.locator("option").filter({ hasText: text });
  await expect(option).toHaveCount(1);
  const value = await option.getAttribute("value");
  if (value === null) throw new Error(`Option ${text} has no value`);
  await select.selectOption(value);
}

async function openTerminal(page: Page) {
  await page.goto("/");
  await expect(page).toHaveTitle(/AegisQuant/);
  await expect(page.getByRole("heading", { name: "Company research" })).toBeVisible();
}

async function openView(page: Page, name: string) {
  await page.getByRole("navigation").getByRole("button", { name, exact: true }).click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
}

async function expectNoHorizontalOverflow(page: Page, view: string) {
  const viewportOverflow = await page.evaluate(() =>
    document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(viewportOverflow, view).toBeLessThanOrEqual(1);
}

test("recovers a lost approval response and compares two saved filing vintages", async ({ page }) => {
  const approvalRequests: { operation_id: string }[] = [];
  const isApproval = (url: URL) => url.pathname === "/v1/approvals";
  await page.route(isApproval, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    approvalRequests.push(route.request().postDataJSON());
    if (approvalRequests.length !== 1) return route.continue();

    const saved = await route.fetch();
    expect(saved.ok()).toBeTruthy();
    await route.abort("failed");
  });

  await openTerminal(page);
  const vintage = page.getByRole("combobox", { name: "Filing vintage" });
  await selectDisplayedOption(vintage, "2025-06-30");
  await page.getByRole("button", { name: "Run research" }).click();

  const reviewer = page.getByRole("textbox", { name: "Reviewer", exact: true });
  const rationale = page.getByRole("textbox", { name: "Rationale", exact: true });
  const approve = page.getByRole("button", { name: "Approve revision" });
  const history = page.getByRole("table", { name: "Thesis history" });
  await reviewer.fill("Casey Analyst");
  await rationale.fill("Reviewed the first eligible filing.");
  await approve.click();

  await expect(page.getByText("Could not reach the terminal. Retry to recover the same approval.")).toBeVisible();
  await expect(reviewer).toHaveValue("Casey Analyst");
  await expect(rationale).toHaveValue("Reviewed the first eligible filing.");
  await approve.click();
  await expect(page.getByText("Revision saved.", { exact: true })).toBeVisible();
  expect(approvalRequests).toHaveLength(2);
  expect(approvalRequests[0].operation_id).toBeTruthy();
  expect(approvalRequests[1]).toEqual(approvalRequests[0]);
  await expect(history.locator("tbody tr")).toHaveCount(1);

  await selectDisplayedOption(vintage, "2025-07-01");
  await page.getByRole("button", { name: "Run research" }).click();
  await reviewer.fill("Casey Analyst");
  await rationale.fill("Reviewed the amended filing.");
  await approve.click();
  await expect(history.locator("tbody tr")).toHaveCount(2);
  expect(approvalRequests[2].operation_id).not.toBe(approvalRequests[0].operation_id);

  await page.reload();
  await selectDisplayedOption(vintage, "2025-07-01");
  await page.getByRole("button", { name: "Run research" }).click();
  await expect(history.locator("tbody tr")).toHaveCount(2);
  await selectDisplayedOption(page.getByRole("combobox", { name: "Previous revision" }), "1");
  await selectDisplayedOption(page.getByRole("combobox", { name: "Current revision" }), "2");
  const comparisonResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/v1/reviews/CMPD/comparison",
  );
  await page.getByRole("button", { name: "Compare revisions" }).click();
  const received = await comparisonResponse;
  expect(received.ok(), `Thesis comparison returned HTTP ${received.status()}`).toBeTruthy();
  const comparison: { evidence_added: string[]; evidence_removed: string[] } =
    await received.json();
  expect(comparison.evidence_added.length).toBeGreaterThan(0);
  expect(comparison.evidence_removed.length).toBeGreaterThan(0);
  const added = page.getByRole("heading", { name: "Added evidence" }).locator("..");
  const removed = page.getByRole("heading", { name: "Removed evidence" }).locator("..");
  await expect(added.getByText(comparison.evidence_added[0], { exact: true })).toBeVisible();
  await expect(removed.getByText(comparison.evidence_removed[0], { exact: true })).toBeVisible();

  const beforeSecondFiling = await page.request.get("/v1/reviews/CMPD/comparison", {
    params: { previous: 1, current: 2, as_of: "2025-06-30T23:59:59Z" },
  });
  expect(beforeSecondFiling.status()).toBe(422);
  expect(await beforeSecondFiling.json()).toEqual({ detail: "requested versions unavailable at cutoff" });
});

test("compares captured filing cells, enforces the cutoff, and exports citations", async ({ page }) => {
  await openTerminal(page);
  await openView(page, "Filing review");
  const previous = page.getByRole("textbox", { name: "Previous accession" });
  const current = page.getByRole("textbox", { name: "Current accession" });
  const cutoff = page.getByRole("textbox", { name: "Evidence cutoff" });
  const find = page.getByRole("button", { name: "Find archived filings" });
  const catalog = page.getByRole("table", { name: "Archived filings" });
  const priorFiling = catalog.getByRole("row", { name: /0000000001-24-000001/ });
  const laterFiling = catalog.getByRole("row", { name: /0000000001-25-000001/ });
  const compare = page.getByRole("button", { name: "Compare filings" });
  const changes = page.getByRole("table", { name: "Quarterly filing changes" });
  const cells = page.getByRole("table", { name: "Verified archived cells" });

  await cutoff.fill("2025-08-01T23:59:59Z");
  await find.click();
  await expect(catalog.locator("tbody tr")).toHaveCount(1);
  await expect(laterFiling).toHaveCount(0);
  await priorFiling.getByRole("button", { name: "Use as previous" }).click();
  await expect(previous).toHaveValue("0000000001-24-000001");
  await current.fill("0000000001-25-000001");
  await compare.click();
  await expect(page.getByRole("table", { name: "Filing changes", exact: true })
    .getByText("Input after cutoff", { exact: true })).toHaveCount(3);
  await expect(cells).toHaveCount(0);

  await cutoff.fill("2025-08-02T00:00:00Z");
  await find.click();
  await expect(catalog.locator("tbody tr")).toHaveCount(2);
  await current.clear();
  await laterFiling.getByRole("button", { name: "Use as current" }).click();
  await expect(current).toHaveValue("0000000001-25-000001");
  await compare.click();
  await expect(changes.getByText(/^-3(\.0+)? Percentage points$/)).toBeVisible();
  const inventory = changes.getByRole("row", { name: /^Inventory balance/ }).getByRole("cell").last();
  await expect(inventory).toHaveText("20000 USD");
  await expect(page.getByText(/Inventory was .* a change of \+20,?000 USD/)).toBeVisible();
  await expect(changes.getByText(/^2\.74 USD$/)).toBeVisible();
  await expect(cells.locator("tbody tr")).toHaveCount(8);
  const sales = cells.getByRole("row", { name: /Net sales 2000000 USD 2025-06-30/ });
  const link = sales.getByRole("link", { name: "Net sales", exact: true });
  await expect(link).toHaveAttribute("href", "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/demo-2025.htm#sales");
  const citation = page.getByRole("link", { name: "Source 1", exact: true }).first();
  const anchor = await citation.getAttribute("href");
  await citation.click();
  await expect(page).toHaveURL((url) => url.hash === anchor);

  const csvDownload = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export CSV" }).click();
  const exported = await csvDownload;
  expect(exported.suggestedFilename()).toBe("filing-comparison.csv");
  const csv = await readFile(await exported.path(), "utf8");
  expect(csv).toContain("gross_margin_pct,compared");
  expect(csv).toContain("demo-2024.htm#sales");
  expect(csv).toContain("demo-2025.htm#sales");

  const modelDesk = page.getByRole("region", { name: "Model-assisted filing review" });
  await modelDesk.getByRole("button", { name: "Run model review" }).click();
  await expect(modelDesk.getByText("The selected research model is not configured.")).toBeVisible();
  const receipt = await modelDesk.getByRole("link", { name: "Open model review receipt" }).getAttribute("href");
  expect(receipt).toMatch(/^\/v1\/filings\/desk\/[a-f0-9]{64}$/);
  const stored = await page.request.get(receipt!);
  expect(stored.ok()).toBeTruthy();
  expect(await stored.json()).toMatchObject({
    status: "failed",
    error: "provider_configuration",
    dataset_kind: "synthetic",
    attempts: [],
  });
  const packet = await modelDesk.getByRole("link", { name: "Open evidence packet" }).getAttribute("href");
  expect(packet).toBe(receipt + "/packet");
  const evidence = await page.request.get(packet!);
  expect(evidence.ok()).toBeTruthy();
  expect(await evidence.json()).toMatchObject({
    dataset_kind: "synthetic",
    question: "What was the change in gross margin between these filings?",
  });
  await expect(changes.getByText(/^-3(\.0+)? Percentage points$/)).toBeVisible();
});

test("renders research and navigates the terminal at mobile width", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setViewportSize({ width: 390, height: 844 });
  await openTerminal(page);
  await expect(page.getByRole("combobox", { name: "Company", exact: true })).toBeVisible();
  const statements = page.getByRole("table", { name: "Financial statements" });
  const revenue = statements.getByRole("button", { name: /^Revenue source,/ }).first();
  await revenue.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText("Line-item source IDs")).toBeVisible();
  await page.getByRole("combobox", { name: "Sensitivity" }).selectOption("bull");
  const sensitivity = page.getByRole("table", { name: "Valuation sensitivity" });
  await expect(sensitivity).toBeVisible();
  await expect(sensitivity.locator("tbody tr").first().getByRole("cell").last()).toHaveText(
    /^-?\$[\d,]+\.\d{2}$/,
  );
  await expect(sensitivity).not.toContainText("NaN");
  const foreignWrite = await page.request.put("/v1/watchlist/CMPD", {
    headers: { Origin: "https://foreign.test" },
  });
  expect(foreignWrite.status()).toBe(403);
  expect(await (await page.request.get("/v1/watchlist")).json()).not.toContain("CMPD");
  await page.getByRole("button", { name: "Add to watchlist" }).click();
  await expect(page.getByRole("button", { name: "Remove from watchlist" })).toBeVisible();
  const reportDownload = page.waitForEvent("download");
  await page.getByRole("link", { name: "Export report" }).click();
  expect((await reportDownload).suggestedFilename()).toBe("cmpd-dossier.md");
  await page.reload();
  await expect(page.getByRole("button", { name: "Remove from watchlist" })).toBeVisible();
  await page.getByRole("button", { name: "Remove from watchlist" }).click();
  await expect(page.getByRole("button", { name: "Add to watchlist" })).toBeVisible();

  await openView(page, "Filing review");
  await expect(page.getByRole("table", { name: "Filing evidence" })).toBeVisible();
  await expectNoHorizontalOverflow(page, "Filing review");

  await openView(page, "Strategy lab");
  await page.getByRole("combobox", { name: "Study" }).selectOption("events");
  await expect(page.getByRole("table", { name: "Study results" })).toBeVisible();
  await page.getByRole("button", { name: "Replay research audit" }).click();
  await expect(page.getByText("nvda-earnings-demo · 2024-02-23 · Audit approved")).toBeVisible();
  const stages = page.getByRole("table", { name: "Audited research stages" });
  await expect(stages.getByRole("row", { name: /Coordinator/ })).toBeVisible();
  const forecasts = page.getByRole("table", { name: "Forecast audit" });
  await expect(forecasts.getByRole("row", { name: /^NVDA / })).toBeVisible();
  await page.getByText("Audited claims and original evidence links", { exact: true }).click();
  const auditEvidence = page.locator("details[open] pre");
  await expect(auditEvidence).toContainText(/"evidence_id":/);
  await expect(auditEvidence).toContainText(/"digest": "[0-9a-f]{64}"/);
  await expectNoHorizontalOverflow(page, "Strategy lab");

  await openView(page, "Paper portfolio");
  const paperResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/v1/paper/backtest",
  );
  await page.getByRole("button", { name: "Run fixture backtest" }).click();
  const backtest = await paperResponse;
  expect(backtest.ok(), `Paper backtest returned HTTP ${backtest.status()}`).toBeTruthy();
  await expect(page.getByRole("table", { name: "Portfolio and benchmark value" })).toBeVisible({ timeout: 12_000 });
  const attribution = page.getByRole("table", { name: "P&L attribution" });
  await expect(attribution.locator("tbody tr").first()).toBeVisible();
  const paper: {
    attribution: { net_pnl: number; reconciliation_residual: number; contributions: { net_pnl: number }[] };
    series: unknown[];
  } = await backtest.json();
  const { net_pnl, reconciliation_residual, contributions } = paper.attribution;
  const contributed = contributions.reduce((total, row) => total + row.net_pnl, 0);
  expect(contributed + reconciliation_residual).toBeCloseTo(net_pnl, 5);
  expect(Math.abs(reconciliation_residual)).toBeLessThan(0.01 * paper.series.length);
  await expect(page.getByText(/Net P&L .* · Rounding/)).toContainText(`${reconciliation_residual.toFixed(6)} USD`);
  await expectNoHorizontalOverflow(page, "Paper portfolio");

  await openView(page, "Experiments");
  await page.getByRole("button", { name: "Evaluate fixture" }).click();
  await expect(page.getByRole("table", { name: "Experiment receipt" })).toBeVisible();
  const costResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/v1/experiments/execution-costs",
  );
  await page.getByRole("button", { name: "Run cost scenarios" }).click();
  const costStudy = await costResponse;
  expect(costStudy.ok(), `Cost study returned HTTP ${costStudy.status()}`).toBeTruthy();
  const scenarios = page.getByRole("table", { name: "Execution cost scenarios" });
  await expect(scenarios.getByRole("row", { name: /^Base / })).toBeVisible({ timeout: 12_000 });
  await expect(scenarios.getByRole("row", { name: /^Doubled costs / })).toBeVisible();
  const study = await costStudy.json();
  expect(study.dataset_kind).toBe("illustrative");
  expect(study.stress.multiplier).toBe(2);
  expect(study.stress.total_cost).toBeGreaterThan(study.base.total_cost);
  expect(study.stress.backtest_hash).not.toBe(study.base.backtest_hash);
  await page.getByText("Cost study receipt", { exact: true }).click();
  await expect(page.locator("details[open] pre")).toContainText(study.content_hash);
  await expectNoHorizontalOverflow(page, "Experiments");

  expect(errors).toEqual([]);
});
