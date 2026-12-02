import { test, expect } from '@playwright/test';

test('analyst desk starts offline with a visible main landmark', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  // Each project journey provides its own private, deterministic API fixtures.
  // This smoke exercises the desk's empty/offline state without a backend.
  await page.route('**/v1/**', route => route.fulfill({
    status: 503, contentType: 'application/json', body: '{"state":"offline"}',
  }));
  const response = await page.goto('/');
  expect(response?.ok()).toBe(true);
  await expect(page.getByRole('main')).toBeVisible();
  expect(errors).toEqual([]);
});
