import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { conversationLabel, isTurnLimit, noticeVisible, turnToItems } from "../js/chathistory.js";

describe("chat history helpers", () => {
  it("turns a stored turn into assistant items", () => {
    const items = turnToItems({ reply: "Here", cards: [{ id: 1 }, { id: 2 }] });
    assert.equal(items[0].type, "results");
    assert.deepEqual(
      items[0].cards.map((c) => c.id),
      [1, 2],
    );
    assert.equal(items[1].text, "Here");
    assert.deepEqual(turnToItems({ reply: "  ", cards: [] }), []);
    assert.deepEqual(turnToItems(null), []);
  });

  it("recognises the turn limit leniently", () => {
    assert.equal(isTurnLimit({ status: 409 }), true);
    assert.equal(isTurnLimit({ code: "conversation_locked" }), true);
    assert.equal(isTurnLimit({ code: "TURN_LIMIT" }), true);
    assert.equal(isTurnLimit({ code: "daily_quota", status: 429 }), false);
    assert.equal(isTurnLimit({}), false);
  });

  it("shows the notice only while it is unseen", () => {
    assert.equal(noticeVisible({ notice: { text: "x", seen: false } }), true);
    assert.equal(noticeVisible({ notice: { text: "x", seen: true } }), false);
    assert.equal(noticeVisible({ notice: { text: "", seen: false } }), false);
    assert.equal(noticeVisible({}), false);
    assert.equal(noticeVisible(null), false);
  });

  it("labels rows, with a fallback", () => {
    assert.equal(conversationLabel({ title: " Hi " }, "Chat"), "Hi");
    assert.equal(conversationLabel({ title: null }, "Chat"), "Chat");
  });
});
