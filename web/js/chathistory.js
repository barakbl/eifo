/* Pure helpers for the chat history and the first-use notice, kept out of the
 * view so `node --test` can reach them. */

/** The assistant items (as `renderMessage` takes them) for one stored turn. */
export function turnToItems(turn) {
  const items = [];
  const cards = Array.isArray(turn?.cards) ? turn.cards : [];
  if (cards.length) items.push({ type: "results", cards, total: cards.length, pills: [] });
  if (typeof turn?.reply === "string" && turn.reply.trim()) {
    items.push({ type: "text", kind: "answer", text: turn.reply, links: [] });
  }
  return items;
}

/**
 * Whether an error means the conversation hit its turn limit and takes no more
 * messages. The server's code is not fixed yet, so this matches leniently.
 */
export function isTurnLimit({ code = "", status = 0 } = {}) {
  const c = String(code).toLowerCase();
  return status === 409 || /locked|turn_limit|turn-limit|turnlimit|max_turns|too_long/.test(c);
}

/** Whether the first-use notice should show for this config. */
export function noticeVisible(config) {
  const notice = config?.notice;
  return Boolean(notice && notice.text && notice.seen === false);
}

/** A short label for a history row. */
export function conversationLabel(conversation, fallback) {
  const title = String(conversation?.title ?? "").trim();
  return title || fallback;
}
