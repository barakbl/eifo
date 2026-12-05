/* Chat message rendering.
 *
 * Pure functions from event data to DOM nodes. Model text is untrusted: it
 * only ever reaches the page as a text node (`el({text})`, `createTextNode`),
 * never as markup. A `links` entry becomes an anchor only when its id is a
 * title the server actually returned this turn, so the model cannot send a
 * member to an id it invented.
 */

import { el, titleCard } from "./ui.js";

/** Cards shown before "+N more". */
export const CARD_LIMIT = 6;

/** A `#/...` hash and nothing else: no `javascript:` or external URL. */
export function safeCatalogHref(href) {
  return typeof href === "string" && /^#\/[^\s]*$/.test(href) ? href : null;
}

/** Filter pills: strings, or objects with a `label`. */
export function renderPills(pills) {
  const labels = (Array.isArray(pills) ? pills : [])
    .map((pill) => (typeof pill === "string" ? pill : pill?.label))
    .filter((label) => typeof label === "string" && label);
  if (!labels.length) return null;
  return el(
    "ul",
    { class: "chat__pills" },
    labels.map((label) => el("li", { class: "chat__pill", text: label })),
  );
}

/**
 * Text with its links. Offsets are Python code points, so the text is split
 * by code point (a JS string index would drift after an emoji). Links that are
 * unknown, out of range, empty or overlapping are ignored; the text stays.
 */
export function renderText(text, links = [], knownIds = new Set()) {
  const points = Array.from(String(text ?? ""));
  const usable = (Array.isArray(links) ? links : [])
    .filter(
      (link) =>
        link &&
        Number.isInteger(link.start) &&
        Number.isInteger(link.end) &&
        link.start >= 0 &&
        link.end > link.start &&
        link.end <= points.length &&
        knownIds.has(link.id),
    )
    .sort((a, b) => a.start - b.start);

  const nodes = [];
  let cursor = 0;
  for (const link of usable) {
    if (link.start < cursor) continue;
    if (link.start > cursor) nodes.push(document.createTextNode(points.slice(cursor, link.start).join("")));
    nodes.push(
      el("a", {
        class: "chat__link",
        href: `#/title/${encodeURIComponent(String(link.id))}`,
        text: points.slice(link.start, link.end).join(""),
      }),
    );
    cursor = link.end;
  }
  if (cursor < points.length) nodes.push(document.createTextNode(points.slice(cursor).join("")));
  return nodes;
}

/** The result cards, "+N more" and the catalog link. */
export function renderCards(results, language, t) {
  const cards = Array.isArray(results?.cards) ? results.cards : [];
  if (!cards.length) return null;
  const shown = cards.slice(0, CARD_LIMIT);
  const total = Number.isInteger(results.total) ? results.total : cards.length;
  const more = total - shown.length;
  const href = safeCatalogHref(results.catalog_href);

  return el("div", { class: "chat__results" }, [
    el(
      "ul",
      { class: "grid chat__cards" },
      shown.map((card, index) => titleCard(card, language, index, null, t)),
    ),
    more > 0 || href
      ? el("p", { class: "chat__more" }, [
          more > 0 ? el("span", { text: t("chat.moreN", { count: more }) }) : null,
          href ? el("a", { class: "chat__catalog", href, text: t("chat.openCatalog") }) : null,
        ])
      : null,
  ]);
}

/**
 * The refine chips under a result: each re-runs the call with edited arguments
 * and no model. `onRefine(results, chip)` is called on a click; without it
 * (a stored message, say) there are no chips.
 */
export function renderRefineChips(results, t, onRefine) {
  const chips = (Array.isArray(results?.refine) ? results.refine : []).filter(
    (chip) => chip && typeof chip.label === "string" && chip.label,
  );
  if (!chips.length || typeof onRefine !== "function") return null;
  return el(
    "ul",
    { class: "chat__chips", "aria-label": t("chat.refineLabel") },
    chips.map((chip) =>
      el("li", {}, [
        el("button", {
          type: "button",
          class: "chat__chip",
          text: chip.label,
          onClick: (event) => onRefine(results, chip, event?.currentTarget ?? null),
        }),
      ]),
    ),
  );
}

/**
 * The 👍👎 slot. `onVote(value)` (`"up"` or `"down"`) saves the vote and may
 * reject; without it the buttons stay inert. The chosen button is marked with
 * `aria-pressed`, a failed save puts the buttons back.
 */
export function renderFeedbackSlot(t, onVote = null) {
  const buttons = new Map();
  const slot = el("div", { class: "chat__fb", dataset: { slot: "feedback" } });
  const failed = el("span", { class: "chat__fberror", role: "status" });
  for (const [value, emoji, label] of [
    ["up", "👍", t("chat.thumbsUp")],
    ["down", "👎", t("chat.thumbsDown")],
  ]) {
    const button = el("button", {
      type: "button",
      class: "chat__fbbtn",
      disabled: !onVote,
      "aria-pressed": "false",
      "aria-label": label,
      text: emoji,
    });
    buttons.set(value, button);
    slot.append(button);
    if (!onVote) continue;
    button.addEventListener("click", async () => {
      failed.textContent = "";
      delete slot.dataset.error;
      const before = new Map([...buttons].map(([v, b]) => [v, b.getAttribute("aria-pressed")]));
      for (const [v, b] of buttons) {
        b.setAttribute("aria-pressed", v === value ? "true" : "false");
        b.disabled = true;
      }
      try {
        await onVote(value);
      } catch {
        for (const [v, b] of buttons) b.setAttribute("aria-pressed", before.get(v));
        slot.dataset.error = "true";
        failed.textContent = t("chat.feedbackFailed");
      } finally {
        for (const b of buttons.values()) b.disabled = false;
      }
    });
  }
  slot.append(failed);
  return slot;
}

/**
 * One assistant message from the items collected during a turn, in order:
 * `{type: "text", kind, text, links}` or `{type: "results", pills, ...}`.
 */
export function renderMessage(
  items,
  { language, t, withFeedback = false, onRefine = null, onVote = null },
) {
  const known = new Set();
  for (const item of items) {
    if (item.type !== "results") continue;
    for (const card of item.cards ?? []) known.add(card.id);
  }

  const parts = items.map((item) => {
    if (item.type === "results") {
      return el("div", { class: "chat__group" }, [
        renderPills(item.pills),
        renderCards(item, language, t),
        renderRefineChips(item, t, onRefine),
      ]);
    }
    const body = renderText(item.text, item.links, known);
    if (item.kind === "heading") return el("h3", { class: "chat__heading" }, body);
    const cls = item.kind === "why" ? "chat__why" : `chat__text chat__text--${item.kind ?? "answer"}`;
    return el("p", { class: cls }, body);
  });

  return el("article", { class: "chat__msg chat__msg--assistant" }, [
    ...parts,
    withFeedback ? renderFeedbackSlot(t, onVote) : null,
  ]);
}

/** A member's own message. */
export function renderUserMessage(text) {
  return el("div", { class: "chat__msg chat__msg--user" }, [el("p", { text })]);
}
