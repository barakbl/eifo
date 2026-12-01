import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

import { hasFeature, loadFeatures, resetFeatures } from "../js/features.js";

const answer = (body, ok = true) => async () => ({ ok, json: async () => body });

describe("features", () => {
  beforeEach(() => resetFeatures());

  it("is off for everything until the list has loaded", () => {
    assert.equal(hasFeature("x"), false);
  });

  it("turns on what the server lists", async () => {
    await loadFeatures(answer({ features: ["a", "b"] }));
    assert.equal(hasFeature("a"), true);
    assert.equal(hasFeature("c"), false);
  });

  it("asks once", async () => {
    let calls = 0;
    const fetchImpl = async () => {
      calls += 1;
      return { ok: true, json: async () => ({ features: ["a"] }) };
    };
    await Promise.all([loadFeatures(fetchImpl), loadFeatures(fetchImpl)]);
    assert.equal(calls, 1);
  });

  it("treats an error status as no features", async () => {
    await loadFeatures(answer({ features: ["a"] }, false));
    assert.equal(hasFeature("a"), false);
  });

  it("treats a network failure as no features, without throwing", async () => {
    await loadFeatures(async () => {
      throw new TypeError("offline");
    });
    assert.equal(hasFeature("a"), false);
  });

  it("ignores a malformed body", async () => {
    await loadFeatures(answer({ features: "a" }));
    assert.equal(hasFeature("a"), false);
    resetFeatures();
    await loadFeatures(answer({ features: ["a", 3, null] }));
    assert.equal(hasFeature("a"), true);
  });

  it("asks again after a reset", async () => {
    await loadFeatures(answer({ features: ["a"] }));
    resetFeatures();
    assert.equal(hasFeature("a"), false);
    await loadFeatures(answer({ features: [] }));
    assert.equal(hasFeature("a"), false);
  });
});
