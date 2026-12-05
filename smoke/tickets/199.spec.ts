import { test, expect } from "@mifal/smoke";

// Ticket 199, chat turn loop. Read-only: only the config route is called; a turn
// would start the model, so it is not posted here.
//
// The toggle `eifo-193-chat` decides what the route does: with it off the route
// does not exist (404, never a 401 or a 5xx); with it on, it answers the shape
// the chat panel reads.
test("chat config is hidden by the toggle, or well formed", async ({ page }) => {
  const response = await page.request.get("/api/v1/me/chat/config");

  expect([200, 404]).toContain(response.status());
  if (response.status() === 404) {
    // Not the web app's HTML either: the API says no, in JSON.
    expect(response.headers()["content-type"] ?? "").not.toContain("text/html");
    return;
  }
  const body = await response.json();
  expect(typeof body.available).toBe("boolean");
  expect(typeof body.label).toBe("string");
  expect(Array.isArray(body.starters)).toBe(true);
});
