import assert from "node:assert/strict";
import { before, describe, it } from "node:test";

import { translate } from "../js/i18n.js";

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
}

function find(node, predicate, found = []) {
  if (predicate(node)) found.push(node);
  for (const child of node.children ?? []) find(child, predicate, found);
  return found;
}

const t = (key, values) => translate("en", key, values);
const tHe = (key, values) => translate("he", key, values);
let debug;
let chat;

before(async () => {
  globalThis.document = {
    createElement: (tag) => new Element(tag),
    createElementNS: (_ns, tag) => new Element(tag),
    createTextNode: (text) => new TextNode(text),
  };
  debug = await import("../js/chatdebug.js");
  chat = await import("../js/chatrender.js");
});

/** The Tarantino turn: `find` found no person, step 2 made no call. */
function tarantino() {
  return {
    turn: { profile: "local", model: "qwen", host: "llm.example", lang: "he", ms_queued: 0, quota_left: 39, cached_warm: true, prefix_chars: 4000, prefix_tokens_est: 1000, prefix_hash: "abc123", deadline_s: 45 },
    steps: [
      { n: 1, request: { messages: 1, tools: 9, max_tokens: null, explain: false }, reply: { text: "", calls: [{ id: "c1", name: "find", args: { query: "טרנטינו" } }], finish: "tools" }, tokens: { input: 145, cached: 5764, output: 29 }, ms: 1900 },
      { n: 2, request: { messages: 3, tools: 9, max_tokens: null, explain: false }, reply: { text: "", calls: [], finish: "done" }, tokens: { input: 10, cached: 5800, output: 2 }, ms: 800 },
    ],
    tools: [
      { step: 1, id: "c1", name: "find", args: { query: "טרנטינו" }, ms: 120, is_error: false, result: '{"people":[],"titles":[{"id":10765}]}', counts: { people: 0, titles: 1 }, titles: ["בית טרנטינו-פיק (10765)"], cards: 0, card_ids: [], role: "lookup", added: [10765] },
    ],
    end: { outcome: "empty", why: "step 2: the model made no tool call and its text was not a usable reply → empty", ms: 2700 },
  };
}

const lines = (node) =>
  find(node, (n) => /chat-debug__(line|step|outcome|turn|summary)\b/.test(n.className)).map(
    (n) => n.textContent,
  );

describe("mergeDebug", () => {
  it("folds the events into the stored shape", () => {
    let trace = null;
    for (const data of [
      { kind: "turn", profile: "local" },
      { kind: "step", n: 1 },
      { kind: "tool", step: 1, name: "find" },
      { kind: "step", n: 2 },
      { kind: "end", outcome: "empty", why: "w", ms: 3 },
    ]) {
      trace = debug.mergeDebug(trace, data);
    }
    assert.equal(trace.turn.profile, "local");
    assert.deepEqual(trace.steps.map((s) => s.n), [1, 2]);
    assert.equal(trace.tools[0].name, "find");
    assert.deepEqual(trace.end, { outcome: "empty", why: "w", ms: 3 });
    assert.equal("kind" in trace.end, false);
  });

  it("ignores unknown kinds and missing data", () => {
    const trace = debug.mergeDebug(debug.mergeDebug(null, { kind: "nope" }), undefined);
    assert.deepEqual(trace.steps, []);
  });
});

describe("the lines", () => {
  it("reads like the timeline in the ticket", () => {
    const trace = tarantino();
    assert.equal(
      debug.stepLine(trace.steps[0]),
      'Model step 1 · 1.9 s · 145 in / 5,764 cached / 29 out → find {"query":"טרנטינו"}',
    );
    assert.equal(
      debug.toolLine(trace.tools[0]),
      "find · 120 ms → people 0, titles 1: בית טרנטינו-פיק (10765)",
    );
    assert.match(debug.stepLine(trace.steps[1]), /→ no tool call$/);
    assert.match(debug.outcomeLine(trace.end), /^Outcome: empty: step 2: the model made no tool call/);
  });

  it("shows the model's text when it said something without a call", () => {
    const step = { n: 2, reply: { text: "I  don't\nknow", calls: [] }, tokens: {}, ms: 0 };
    assert.match(debug.stepLine(step), /→ no tool call, text: "I don't know"$/);
  });

  it("names cards, errors and an unfinished turn", () => {
    assert.equal(
      debug.toolSummary({ cards: 2, card_ids: [1, 2], counts: {}, titles: [] }),
      "2 cards (1, 2)",
    );
    assert.equal(debug.toolSummary({ is_error: true }), "error");
    assert.equal(debug.outcomeLine(null), "The turn is still running…");
  });

  it("is English whatever the translator says", () => {
    assert.match(debug.outcomeLine({ outcome: "empty", why: "x" }), /^Outcome: empty: x$/);
  });
});

const HEBREW = /[\u0590-\u05ff]/;
const hints = (node) => find(node, (n) => n.className === "chat-debug__hint").map((n) => n.textContent);

describe("a Hebrew page", () => {
  it("still gets an English, left-to-right panel", () => {
    const node = debug.renderDebug(tarantino(), { t: tHe, enabled: true });
    assert.equal(node.attrs.dir, "ltr");
    assert.equal(node.attrs.lang, "en");
    assert.equal(find(node, (n) => n.tag === "summary")[0].textContent, "Debug");
    // Only catalog data (the query, the title name) may be Hebrew.
    const own = find(node, (n) => n.tag !== "pre" && !/chat-debug__(line|step)/.test(n.className));
    for (const n of own) {
      if (n.children.length === 0 && n.textContent) assert.doesNotMatch(n.textContent, HEBREW);
    }
    assert.equal(find(node, (n) => n.tag === "button")[0].textContent, "Copy trace as JSON");
  });

  it("says Copied / Couldn't copy in English", async () => {
    const ok = debug.renderDebug(tarantino(), { t: tHe, enabled: true, writeText: async () => {} });
    await find(ok, (n) => n.tag === "button")[0].listeners.click();
    assert.equal(find(ok, (n) => n.className === "chat-debug__copied")[0].textContent, "Copied");
    const bad = debug.renderDebug(tarantino(), {
      t: tHe,
      enabled: true,
      writeText: async () => {
        throw new Error("x");
      },
    });
    await find(bad, (n) => n.tag === "button")[0].listeners.click();
    assert.equal(find(bad, (n) => n.className === "chat-debug__copied")[0].textContent, "Couldn't copy");
  });

  it("has no Hebrew chat.debug strings left", () => {
    assert.equal(tHe("chat.debug.title"), "chat.debug.title");
    assert.equal(t("chat.debug.title"), "chat.debug.title");
  });

  it("describes every kind of row in one sentence", () => {
    const trace = tarantino();
    trace.tools.push({ step: 2, name: "find", args: {}, ms: 1, is_error: true, result: "boom" });
    const all = hints(debug.renderDebug(trace, { t: tHe, enabled: true }));
    for (const re of [/profile, model and host/, /One call to the model/, /A tool the server ran/, /How the turn ended/, /arguments the model passed/, /raw result/, /without calling a tool/, /tool failed/]) {
      assert.ok(all.some((h) => re.test(h)), String(re));
    }
    const running = hints(debug.renderDebug({ ...tarantino(), end: null }, { t: tHe, enabled: true }));
    assert.ok(running.some((h) => /still working/.test(h)));
    const none = hints(debug.renderDebug(null, { t: tHe, enabled: true }));
    assert.equal(none.length, 1);
    for (const h of [...all, ...running, ...none]) {
      assert.ok(h.length > 0);
      assert.ok(h.split(/[.!?]\s/).length <= 2, h);
      assert.doesNotMatch(h, HEBREW);
    }
  });
});

describe("renderDebug", () => {
  it("renders nothing when the debug mode is off", () => {
    assert.equal(debug.renderDebug(null, { t, enabled: false }), null);
    assert.equal(debug.renderDebug(undefined, { t }), null);
  });

  it("is a closed disclosure called Debug", () => {
    const node = debug.renderDebug(tarantino(), { t, enabled: true });
    assert.equal(node.tag, "details");
    assert.equal(node.open, false);
    assert.equal(find(node, (n) => n.tag === "summary")[0].textContent, "Debug");
  });

  it("stays open across a repaint when told, and reports toggling", () => {
    const seen = [];
    const node = debug.renderDebug(tarantino(), { t, enabled: true, open: true, onToggle: (o) => seen.push(o) });
    assert.equal(node.open, true);
    node.open = false;
    node.listeners.toggle();
    assert.deepEqual(seen, [false]);
  });

  it("lists turn, steps, tools in order and ends with the outcome", () => {
    const node = debug.renderDebug(tarantino(), { t, enabled: true });
    const text = lines(node);
    const step1 = text.findIndex((l) => l.startsWith("Model step 1"));
    const tool = text.findIndex((l) => l.startsWith("find · 120 ms"));
    const step2 = text.findIndex((l) => l.startsWith("Model step 2"));
    assert.ok(step1 < tool && tool < step2, text.join("\n"));
    assert.match(text.at(-1), /^Outcome: empty: step 2/);
  });

  it("holds arguments and the raw result in left-to-right monospace blocks", () => {
    const node = debug.renderDebug(tarantino(), { t, enabled: true });
    const blocks = find(node, (n) => n.tag === "pre");
    assert.equal(blocks.length, 2);
    for (const block of blocks) assert.equal(block.attrs.dir, "ltr");
    assert.match(blocks[0].textContent, /"query": "טרנטינו"/);
    assert.equal(blocks[1].textContent, tarantino().tools[0].result);
    // The raw result is behind a disclosure of its own.
    assert.equal(find(node, (n) => n.tag === "details" && n !== node).length, 1);
  });

  it("keeps hostile text as text", () => {
    const trace = tarantino();
    trace.tools[0].result = "<img src=x onerror=alert(1)>";
    trace.end.why = "<script>alert(1)</script>";
    const node = debug.renderDebug(trace, { t, enabled: true });
    assert.deepEqual(find(node, (n) => ["img", "script"].includes(n.tag)), []);
  });

  it("says so when no trace was stored for the turn", () => {
    const node = debug.renderDebug(null, { t, enabled: true });
    assert.match(find(node, (n) => n.className === "chat-debug__none")[0].textContent, /No trace was stored/);
    assert.equal(find(node, (n) => n.tag === "button").length, 0);
  });

  it("copies the trace as JSON", async () => {
    const written = [];
    const node = debug.renderDebug(tarantino(), { t, enabled: true, writeText: async (s) => written.push(s) });
    const button = find(node, (n) => n.tag === "button")[0];
    assert.equal(button.textContent, "Copy trace as JSON");
    await button.listeners.click();
    assert.deepEqual(JSON.parse(written[0]), tarantino());
    assert.equal(find(node, (n) => n.className === "chat-debug__copied")[0].textContent, "Copied");
  });

  it("says when the copy failed", async () => {
    const node = debug.renderDebug(tarantino(), {
      t,
      enabled: true,
      writeText: async () => {
        throw new Error("denied");
      },
    });
    await find(node, (n) => n.tag === "button")[0].listeners.click();
    assert.equal(find(node, (n) => n.className === "chat-debug__copied")[0].textContent, "Couldn't copy");
  });

  it("puts the instant paths' tool first when there is no model step", () => {
    const trace = { turn: null, steps: [], tools: [{ step: 0, name: "whats_new", args: {}, ms: 5, counts: {}, titles: [], cards: 3, card_ids: [1, 2, 3], result: "" }], end: { outcome: "recipe", why: "instant: recipe, no model step", ms: 9 } };
    const text = lines(debug.renderDebug(trace, { t, enabled: true }));
    assert.match(text[1], /^whats_new · 5 ms → 3 cards/);
    assert.match(text.at(-1), /^Outcome: recipe: instant/);
  });
});

describe("renderMessage with a debug panel", () => {
  const items = [{ type: "text", kind: "answer", text: "hello", links: [] }];

  it("has no trace of it when debug is off", () => {
    const node = chat.renderMessage(items, { language: "en", t });
    assert.equal(find(node, (n) => /chat-debug/.test(n.className)).length, 0);
  });

  it("puts the disclosure under the answer when debug is on", () => {
    const node = chat.renderMessage(items, {
      language: "en",
      t,
      debug: { trace: tarantino(), enabled: true },
    });
    assert.equal(node.children.at(-1).className, "chat-debug");
  });

  it("shows the no-trace note for a stored turn without one", () => {
    const node = chat.renderMessage(items, { language: "en", t, debug: { trace: null, enabled: true } });
    assert.match(node.textContent, /No trace was stored/);
  });
});
