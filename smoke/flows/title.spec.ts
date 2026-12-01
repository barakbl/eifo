import { test, expect } from "@mifal/smoke";

// Read-only: picks one title through the API and opens its page.
test("title page renders", async ({ page, request }) => {
  const res = await request.get("/api/v1/titles?page_size=1");
  expect(res.status()).toBe(200);
  const body = await res.json();
  const id = body.items[0].id;
  await page.goto(`/#/title/${id}`);
  await expect(page.locator("h1.detail__title")).toBeVisible();
});
