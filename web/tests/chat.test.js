import assert from "node:assert/strict";
import { before, describe, it } from "node:test";

import { translate } from "../js/i18n.js";
import { pageTabs } from "../js/router.js";
import { classifyError, configState, fitTextarea } from "../js/views/chat.js";

/* A just-enough DOM: elements and text nodes, no HTML parsing. Because nothing
 * here can parse markup, "no element was created for hostile text" is checkable
 * by walking the tree. */
class TextNode {
  constructor(text) {
    this.nodeType = 3;
    this.textContent = text;
  }
}
class Element {
  constructor(tag) {
    this.nodeType = 1;
    this.tag = tag;
    this.attrs = {};
    this.children = [];
    this.dataset = {};
    this.listeners = {};
    this.className = "";
    this._text = null;
    this.style = { setProperty() {} };
  }
  set textContent(value) {
    this._text = String(value);
    this.children = [];
  }
  get textContent() {
    return this._text ?? this.children.map((c) => c.textContent).join("");
  }
  setAttribute(key, value) {
    this.attrs[key] = value;
  }
  addEventListener(type, handler) {
    this.listeners = { ...this.listeners, [type]: handler };
  }
  getAttribute(key) {
    return this.attrs[key] ?? null;
  }
  append(...nodes) {
    this.children.push(...nodes);
  }
  replaceChildren(...nodes) {
    this._text = null;
    this.children = nodes;
  }
}

function walk(node, visit) {
  visit(node);
  for (const child of node.children ?? []) walk(child, visit);
}

const t = (key, values) => translate("en", key, values);
let chat;

before(async () => {
  globalThis.document = {
    createElement: (tag) => new Element(tag),
    createElementNS: (_ns, tag) => new Element(tag),
    createTextNode: (text) => new TextNode(text),
  };
  chat = await import("../js/chatrender.js");
});

const card = (id) => ({ id, title: `Film ${id}`, availability: [] });

describe("renderText", () => {
  it("keeps hostile text as a text node", () => {
    const nodes = chat.renderText("<img src=x onerror=alert(1)>", [], new Set());
    assert.equal(nodes.length, 1);
    assert.equal(nodes[0].nodeType, 3);
    assert.equal(nodes[0].textContent, "<img src=x onerror=alert(1)>");
  });

  it("links only ids the server returned", () => {
    const links = [
      { id: 1, start: 4, end: 9 },
      { id: 99, start: 13, end: 17 },
    ];
    const nodes = chat.renderText("Try Alpha or Beta", links, new Set([1]));
    assert.deepEqual(
      nodes.map((n) => [n.tag ?? "text", n.textContent]),
      [
        ["text", "Try "],
        ["a", "Alpha"],
        ["text", " or Beta"],
      ],
    );
    assert.equal(nodes[1].attrs.href, "#/title/1");
  });

  it("counts offsets in code points, not UTF-16 units", () => {
    const nodes = chat.renderText("🎬 Alpha", [{ id: 1, start: 2, end: 7 }], new Set([1]));
    assert.equal(nodes[1].textContent, "Alpha");
  });

  it("ignores bad, out-of-range and overlapping offsets", () => {
    const links = [
      { id: 1, start: -1, end: 3 },
      { id: 1, start: 2, end: 99 },
      { id: 1, start: 3, end: 3 },
      { id: 1, start: 0, end: 4 },
      { id: 1, start: 2, end: 6 },
    ];
    const nodes = chat.renderText("abcdefgh", links, new Set([1]));
    assert.equal(nodes.map((n) => n.textContent).join(""), "abcdefgh");
    assert.equal(nodes.filter((n) => n.tag === "a").length, 1);
  });
});

describe("renderCards", () => {
  const findAll = (node, pick) => {
    const found = [];
    walk(node, (n) => {
      if (pick(n)) found.push(n);
    });
    return found;
  };
  const buttons = (node) => findAll(node, (n) => n.tag === "button");
  const anchors = (node) => findAll(node, (n) => n.tag === "a" && n.attrs.href?.startsWith("#/?"));
  const many = (from, count) => Array.from({ length: count }, (_, i) => card(from + i));

  it("never renders +N more as dead text: without paging it joins the catalog link", () => {
    const some = chat.renderCards(
      { cards: [card(1), card(2)], total: 5, catalog_href: "#/?q=x" },
      "en",
      t,
    );
    assert.equal(buttons(some).length, 0);
    const links = anchors(some);
    assert.equal(links.length, 1);
    assert.equal(links[0].textContent, "3 more in the catalog");
    assert.equal(links[0].attrs.href, "#/?q=x");

    const all = chat.renderCards({ cards: [card(1)], total: 1, catalog_href: "#/?q=x" }, "en", t);
    assert.match(all.textContent, /Open in catalog/);
    assert.doesNotMatch(all.textContent, /more/);
  });

  it("renders no count at all when nothing can be loaded and there is no catalog link", () => {
    const node = chat.renderCards({ cards: [card(1)], total: 9, catalog_href: null }, "en", t);
    assert.doesNotMatch(node.textContent, /more/);
    assert.equal(buttons(node).length, 0);
    assert.equal(anchors(node).length, 0);
  });

  it("opens the cards the browser holds, then loads pages in place", async () => {
    const asked = [];
    const onMore = async (_results, page) => {
      asked.push(page);
      return page === 2
        ? { cards: many(13, 12), total: 30, page, has_more: true }
        : { cards: many(25, 6), total: 30, page, has_more: false };
    };
    const results = {
      tool: "search_titles",
      pageable: true,
      cards: many(1, 12),
      total: 30,
      catalog_href: "#/?q=x",
    };
    const node = chat.renderCards(results, "en", t, { onMore });
    const [button] = buttons(node);
    assert.equal(button.textContent, "+24 more");

    // The first click only shows what was already fetched: no request.
    await button.listeners.click();
    assert.deepEqual(asked, []);
    assert.equal(buttons(node)[0].textContent, "+18 more");

    await buttons(node)[0].listeners.click();
    assert.deepEqual(asked, [2]);
    assert.equal(buttons(node)[0].textContent, "+6 more");

    await buttons(node)[0].listeners.click();
    assert.deepEqual(asked, [2, 3]);
    assert.equal(buttons(node).length, 0);
    assert.match(node.textContent, /Open in catalog/);
    assert.doesNotMatch(node.textContent, /\+\d+ more/);
  });

  it("keeps one button element (so focus survives) and labels it while loading", async () => {
    let release;
    const gate = new Promise((resolve) => {
      release = resolve;
    });
    const onMore = async (_results, page) => {
      await gate;
      return { cards: many(7, 6), total: 20, page, has_more: true };
    };
    const node = chat.renderCards(
      { pageable: true, cards: many(1, 6), total: 20, catalog_href: null },
      "en",
      t,
      { onMore },
    );
    const [button] = buttons(node);
    const pending = button.listeners.click();
    assert.equal(buttons(node)[0], button);
    assert.equal(button.textContent, "Loading…");
    assert.equal(button.disabled, true);
    release();
    await pending;
    assert.equal(buttons(node)[0], button);
    assert.equal(button.disabled, false);
    assert.equal(button.textContent, "+8 more");
  });

  it("restores the button and says so when a page fails to load", async () => {
    let fail = true;
    const onMore = async (_results, page) => {
      if (fail) throw new Error("offline");
      return { cards: many(7, 2), total: 8, page, has_more: false };
    };
    const node = chat.renderCards(
      { pageable: true, cards: many(1, 6), total: 8, catalog_href: null },
      "en",
      t,
      { onMore },
    );
    await buttons(node)[0].listeners.click();
    assert.equal(buttons(node).length, 1);
    assert.equal(buttons(node)[0].textContent, "+2 more");
    assert.match(node.textContent, /Something went wrong/);

    fail = false;
    await buttons(node)[0].listeners.click();
    assert.equal(buttons(node).length, 0);
    assert.doesNotMatch(node.textContent, /Something went wrong/);
  });

  it("falls back to the catalog link when a page comes back empty", async () => {
    const onMore = async () => ({ cards: [], total: 40, page: 2, has_more: true });
    const node = chat.renderCards(
      { pageable: true, cards: many(1, 6), total: 40, catalog_href: "#/?q=x" },
      "en",
      t,
      { onMore },
    );
    await buttons(node)[0].listeners.click();
    assert.equal(buttons(node).length, 0);
    assert.equal(anchors(node)[0].textContent, "34 more in the catalog");
  });

  it("never offers a page to load without a handler (a stored message)", () => {
    const node = chat.renderCards(
      { pageable: true, cards: many(1, 6), total: 40, catalog_href: "#/?q=x" },
      "en",
      t,
    );
    assert.equal(buttons(node).length, 0);
    assert.equal(anchors(node)[0].textContent, "34 more in the catalog");
  });

  it("drops a catalog link that is not an in-app hash", () => {
    for (const href of ["javascript:alert(1)", "https://evil.example/", "//x", ""]) {
      const node = chat.renderCards({ cards: [card(1)], total: 1, catalog_href: href }, "en", t);
      assert.doesNotMatch(node.textContent, /Open in catalog/, href);
    }
  });
});

describe("renderRefineChips", () => {
  const results = {
    tool: "search_titles",
    cards: [card(1)],
    total: 1,
    refine: [
      { label: "Only movies", args: { type: "movie" } },
      { label: "Any service", args: {} },
    ],
  };

  it("makes one button per chip and calls back with the result and the chip", () => {
    const calls = [];
    const node = chat.renderRefineChips(results, t, (r, chip) => calls.push([r, chip]));
    const buttons = [];
    walk(node, (n) => {
      if (n.tag === "button") buttons.push(n);
    });
    assert.deepEqual(
      buttons.map((b) => b.textContent),
      ["Only movies", "Any service"],
    );
    buttons[0].listeners.click();
    buttons[1].listeners.click();
    assert.deepEqual(
      calls.map(([r, chip]) => [r.tool, chip.label, chip.args]),
      [
        ["search_titles", "Only movies", { type: "movie" }],
        ["search_titles", "Any service", {}],
      ],
    );
  });

  it("shows no chips without a handler, or without chips", () => {
    assert.equal(chat.renderRefineChips(results, t, null), null);
    assert.equal(chat.renderRefineChips({ ...results, refine: [] }, t, () => {}), null);
    assert.equal(chat.renderRefineChips({ ...results, refine: [{ label: "" }] }, t, () => {}), null);
  });

  it("puts the chips under the cards of a message, and only with a handler", () => {
    const items = [{ type: "results", ...results }];
    const withChips = chat.renderMessage(items, { language: "en", t, onRefine: () => {} });
    const without = chat.renderMessage(items, { language: "en", t });
    assert.match(withChips.textContent, /Only movies/);
    assert.doesNotMatch(without.textContent, /Only movies/);
  });
});

describe("renderMessage", () => {
  it("builds nodes only, leaves an ungrounded id plain, and has the feedback slot", () => {
    const node = chat.renderMessage(
      [
        { type: "text", kind: "heading", text: "<b>Hi</b>", links: [] },
        { type: "results", cards: [card(1)], total: 1, pills: ["Comedy"] },
        { type: "text", kind: "why", text: "Because Alpha", links: [{ id: 7, start: 8, end: 13 }] },
      ],
      { language: "en", t, withFeedback: true },
    );
    const tags = [];
    let slot = false;
    walk(node, (n) => {
      if (n.tag) tags.push(`${n.tag}.${n.className}`);
      if (n.dataset?.slot === "feedback") slot = true;
    });
    assert.ok(!tags.some((tag) => tag.startsWith("b.")));
    assert.ok(!tags.includes("a.chat__link"));
    assert.match(node.textContent, /<b>Hi<\/b>/);
    assert.match(node.textContent, /Comedy/);
    assert.ok(slot);
  });
});

describe("renderFeedbackSlot", () => {
  const buttons = (slot) => slot.children.slice(0, 2);

  it("is inert without a vote handler", () => {
    const slot = chat.renderFeedbackSlot(t);
    assert.ok(buttons(slot).every((b) => b.attrs.disabled === ""));
  });

  it("sends the vote, marks the chosen button and re-enables both", async () => {
    const votes = [];
    const slot = chat.renderFeedbackSlot(t, async (value) => votes.push(value));
    const [up, down] = buttons(slot);
    await up.listeners.click();
    assert.deepEqual(votes, ["up"]);
    assert.equal(up.attrs["aria-pressed"], "true");
    assert.equal(down.attrs["aria-pressed"], "false");
    assert.ok(!up.disabled && !down.disabled);
    await down.listeners.click();
    assert.equal(down.attrs["aria-pressed"], "true");
    assert.equal(up.attrs["aria-pressed"], "false");
  });

  it("puts the buttons back when saving fails", async () => {
    const slot = chat.renderFeedbackSlot(t, async () => {
      throw new Error("offline");
    });
    const [up] = buttons(slot);
    await up.listeners.click();
    assert.equal(up.attrs["aria-pressed"], "false");
    assert.equal(slot.dataset.error, "true");
    assert.equal(slot.children[2].textContent, t("chat.feedbackFailed"));
  });
});

describe("chat states and tabs", () => {
  it("classifies errors leniently", () => {
    assert.equal(classifyError({ status: 429 }), "quota");
    assert.equal(classifyError({ code: "daily_quota" }), "quota");
    assert.equal(classifyError({ code: "busy" }), "busy");
    assert.equal(classifyError({ code: "timeout" }), "timeout");
    assert.equal(classifyError({ status: 503 }), "unavailable");
    assert.equal(classifyError({ code: "boom" }), "error");
    assert.equal(classifyError({ status: 409 }), "turnLimit");
    assert.equal(classifyError({ code: "turn_limit" }), "turnLimit");
  });

  it("picks the first state from the config", () => {
    assert.equal(configState({ available: false }), "unavailable");
    assert.equal(configState({ available: true, turns_left: 0 }), "quota");
    assert.equal(configState({ available: true, turns_left: null }), "ready");
  });

  it("shows the chat tab only to a signed-in member with the toggle", () => {
    const has = (opts) => pageTabs(opts).some((tab) => tab.route === "chat");
    assert.equal(has({ signedIn: true, chat: true }), true);
    assert.equal(has({ signedIn: true }), false);
    assert.equal(has({ signedIn: false, chat: true }), false);
  });
});

describe("fitTextarea", () => {
  it("sizes the box to its text, and back to auto when it has none", () => {
    const box = { style: {}, scrollHeight: 96 };
    fitTextarea(box);
    assert.equal(box.style.height, "96px");
    box.scrollHeight = 0;
    fitTextarea(box);
    assert.equal(box.style.height, "auto");
  });
});
