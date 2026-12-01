/* Feature toggles, as the server evaluates them for this visitor.
 *
 * `GET /api/v1/features` lists the toggles that are on for the caller's
 * address (everyone for On, only testers for Testers). Load once at startup and
 * ask with `hasFeature`. A failed or malformed answer means no features: the
 * old behaviour is always the default, so a toggle can never break the page.
 */

const URL = "/api/v1/features";

let enabled = new Set();
let loading = null;

/**
 * Fetch the list once; later calls share the first answer.
 * Never rejects. `fetchImpl` is injectable for tests.
 */
export function loadFeatures(fetchImpl = globalThis.fetch) {
  loading ??= (async () => {
    try {
      const response = await fetchImpl(URL, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      if (!response.ok) return enabled;
      const body = await response.json();
      const names = Array.isArray(body?.features) ? body.features : [];
      enabled = new Set(names.filter((name) => typeof name === "string"));
    } catch {
      // Offline or an old server: no features, which is the safe default.
    }
    return enabled;
  })();
  return loading;
}

/** Whether a toggle is on for this visitor. False until `loadFeatures` settles. */
export function hasFeature(name) {
  return enabled.has(name);
}

/** Forget the answer, so the next `loadFeatures` asks again (after sign-in, say). */
export function resetFeatures() {
  enabled = new Set();
  loading = null;
}
