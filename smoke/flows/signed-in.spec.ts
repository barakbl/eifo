import { test, expect } from "@mifal/smoke";

// `page` is already signed in as the smoke user. Only reads the smoke user's
// own data; nothing is rated, listed or saved.
test("for you page renders", async ({ page }) => {
  await page.goto("/#/for-you");
  await expect(page.locator("h1.page__title")).toBeVisible();
});

test("what's new page renders", async ({ page }) => {
  await page.goto("/#/new");
  await expect(page.locator("h1.page__title")).toBeVisible();
});
