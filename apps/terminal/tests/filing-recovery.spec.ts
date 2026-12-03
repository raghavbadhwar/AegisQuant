import { expect, test, type Page } from "@playwright/test";

const filingPair = {
  previous: "0000000001-24-000001",
  current: "0000000001-25-000001",
  as_of: "2025-08-02T00:00:00Z",
};
const deskPath = (url: URL) => url.pathname === "/v1/filings/desk";
const desk = (page: Page) => page.getByRole("region", { name: "Model-assisted filing review" });
const questionField = (page: Page) => desk(page).getByRole("textbox", { name: "Filing research question" });
const runReview = (page: Page) => desk(page).getByRole("button", { name: "Run model review", exact: true });
const startAnother = (page: Page) => desk(page).getByRole("button", { name: "Start another review", exact: true });
const resumeReview = (page: Page) => desk(page).getByRole("button", { name: "Resume model review", exact: true });
const receiptLink = (page: Page) => desk(page).getByRole("link", { name: "Open model review receipt" });

type DeskCommand = typeof filingPair & {
  question: string;
  operation_id: string;
  resumable?: boolean;
};

async function reopenComparison(page: Page) {
  if (await desk(page).isVisible()) return;
  await page.getByRole("navigation").getByRole("button", { name: "Filing review", exact: true }).click();
  if (await desk(page).isVisible()) return;
  await page.getByRole("textbox", { name: "Previous accession" }).fill(filingPair.previous);
  await page.getByRole("textbox", { name: "Current accession" }).fill(filingPair.current);
  await page.getByRole("textbox", { name: "Evidence cutoff" }).fill(filingPair.as_of);
  await page.getByRole("button", { name: "Compare filings", exact: true }).click();
  await expect(desk(page)).toBeVisible();
}

test("recovers a committed review after response loss and reload, then reopens its receipt", async ({ page }) => {
  const posts: DeskCommand[] = [];
  const question = "How did quarterly inventory change?";
  let originalReceipt: { receipt_hash: string } | undefined;
  await page.route(deskPath, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    posts.push(route.request().postDataJSON());
    if (posts.length !== 1) return route.continue();

    const committed = await route.fetch();
    expect(committed.ok()).toBeTruthy();
    originalReceipt = await committed.json();
    await route.abort("failed");
  });

  await page.goto("/");
  await reopenComparison(page);
  await questionField(page).fill(question);
  await runReview(page).click();
  await expect(desk(page).getByRole("alert")).toBeVisible();
  expect(posts).toEqual([{ ...filingPair, question, operation_id: expect.any(String), resumable: true }]);
  expect(posts[0].operation_id).toBeTruthy();
  expect(originalReceipt?.receipt_hash).toMatch(/^[a-f0-9]{64}$/);

  await page.reload();
  await reopenComparison(page);
  await expect(questionField(page)).toHaveValue(question);
  await expect(questionField(page)).not.toBeEditable();
  await expect(resumeReview(page)).toBeEnabled();
  expect(posts).toHaveLength(1);
  await resumeReview(page).click();
  const path = "/v1/filings/desk/" + originalReceipt!.receipt_hash;
  await expect(receiptLink(page)).toHaveAttribute("href", path);
  expect(posts).toEqual([posts[0], posts[0]]);

  await page.reload();
  const fetched = page.waitForResponse((response) =>
    new URL(response.url()).pathname === path && response.request().method() === "GET",
  );
  await reopenComparison(page);
  const response = await fetched;
  expect(response.ok()).toBeTruthy();
  expect(await response.json()).toEqual(originalReceipt);
  await expect(receiptLink(page)).toHaveAttribute("href", path);
  expect(posts).toHaveLength(2);
});

test("replays an existing legacy draft without changing its operation mode or ID", async ({ page }) => {
  const question = "What changed in gross margin in the older draft?";
  const operationId = "fee776ba-7752-4eb7-b79a-96ae4035f515";
  const legacyCommand = { ...filingPair, question, operation_id: operationId };
  const storageKey = "aegis-filing-desk-" + new URLSearchParams(filingPair).toString();
  const saved = await page.request.post("/v1/filings/desk", { data: legacyCommand });
  expect(saved.ok()).toBeTruthy();
  const originalReceipt = await saved.json();

  const posts: DeskCommand[] = [];
  await page.route(deskPath, async (route) => {
    if (route.request().method() === "POST") posts.push(route.request().postDataJSON());
    await route.continue();
  });
  await page.goto("/");
  await page.evaluate(({ key, draft }) => sessionStorage.setItem(key, JSON.stringify(draft)), {
    key: storageKey,
    draft: { question, operationId, receiptHash: null },
  });
  await reopenComparison(page);
  await expect(questionField(page)).toHaveValue(question);
  await desk(page).getByRole("button", { name: /^(Run|Resume) model review$/ }).click();
  await expect(receiptLink(page)).toHaveAttribute("href", "/v1/filings/desk/" + originalReceipt.receipt_hash);
  expect(posts).toEqual([legacyCommand]);

  await startAnother(page).click();
  await expect(questionField(page)).toHaveValue(question);
  await runReview(page).click();
  await expect(receiptLink(page)).toBeVisible();
  expect(posts).toHaveLength(2);
  expect(posts[1]).toEqual({ ...legacyCommand, operation_id: expect.any(String), resumable: true });
  expect(posts[1].operation_id).not.toEqual(operationId);
});

test("waits for an explicit restart after a recovery conflict", async ({ page }) => {
  const posts: DeskCommand[] = [];
  const conflict = "The filing desk cannot safely resume this operation.";
  await page.route(deskPath, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    posts.push(route.request().postDataJSON());
    if (posts.length === 1) {
      return route.fulfill({ status: 409, json: { detail: conflict } });
    }
    return route.continue();
  });

  await page.goto("/");
  await reopenComparison(page);
  await runReview(page).click();
  await expect(desk(page).getByRole("alert")).toContainText(conflict);
  await expect(questionField(page)).not.toBeEditable();
  await expect(startAnother(page)).toBeEnabled();
  expect(posts).toHaveLength(1);
  expect(posts[0].resumable).toBe(true);

  await startAnother(page).click();
  await expect(questionField(page)).toBeEditable();
  await expect(questionField(page)).toHaveValue(posts[0].question);
  await expect(runReview(page)).toBeEnabled();
  expect(posts).toHaveLength(1);
  await runReview(page).click();
  await expect(receiptLink(page)).toBeVisible();
  expect(posts).toHaveLength(2);
  expect(posts[1]).toEqual({ ...posts[0], operation_id: expect.any(String) });
  expect(posts[1].operation_id).not.toEqual(posts[0].operation_id);
});
