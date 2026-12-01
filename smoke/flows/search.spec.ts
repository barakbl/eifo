import { test, expect } from "@mifal/smoke";

// Read-only: opens the catalog and looks at it. Nothing is saved or rated.
test("catalog home lists titles", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("section.results ul.grid li").first()).toBeVisible();
});
