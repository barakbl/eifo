/* Chat message rendering.
 *
 * Pure functions from event data to DOM nodes. Model text is untrusted: it
 * only ever reaches the page as a text node (`el({text})`, `createTextNode`),
 * never as markup. A `links` entry becomes an anchor only when its id is a
 * title the server actually returned this turn, so the model cannot send a
 * member to an id it invented.
 */

import { renderDebug } from "./chatdebug.js";
import { cardWithReason, sharedReason } from "./picks.js";
import { el, icon } from "./ui.js";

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
    { class: "chat__chips" },
    labels.map((label) => el("li", {}, el("span", { class: "chip", text: label }))),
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

/**
 * The result cards through the shared card and grid, then "+N more" and the
 * catalog link. `actionsFor(titleId)` gives a card its eye and bookmark.
 *
 * "+N more" is always a working control or it is not there. It first shows the
 * cards the browser already holds; then, for a listing that can page and with
 * `onMore(results, page)` given, it loads the next page without the model
 * (resolving `{cards, total, has_more}`) and appends the cards in place. When
 * nothing more can be loaded the count joins the catalog link as one anchor.
 */
export function renderCards(results, language, t, { actionsFor = null, onMore = null } = {}) {
  const cards = Array.isArray(results?.cards) ? results.cards : [];
  if (!cards.length) return null;
  const href = safeCatalogHref(results.catalog_href);
  const build = (card, index) =>
    cardWithReason(card, language, index, t, sharedReason(card, language, t), actionsFor);

  const grid = el("ul", { class: "grid" }, cards.slice(0, CARD_LIMIT).map(build));
  const held = new Set(cards.map((card) => card.id));
  let hidden = cards.slice(CARD_LIMIT);
  let shown = Math.min(cards.length, CARD_LIMIT);
  let total = Number.isInteger(results.total) ? results.total : cards.length;
  let page = Number.isInteger(results.page) && results.page > 0 ? results.page : 1;
  let exhausted = false;
  let failed = false;
  let loading = false;
  const canPage = results.pageable === true && typeof onMore === "function";
  const slot = el("p", { class: "chat__more", "aria-live": "polite" });
  const moreButton = el("button", {
    class: "button button--quiet",
    type: "button",
    onClick: expand,
  });

  const append = (batch) => {
    grid.append(...batch.map((card, index) => build(card, shown + index)));
    shown += batch.length;
  };

  async function loadMore() {
    if (loading) return;
    loading = true;
    failed = false;
    paintMore();
    try {
      const got = await onMore(results, page + 1);
      const fresh = (Array.isArray(got?.cards) ? got.cards : []).filter(
        (card) => card && !held.has(card.id),
      );
      page += 1;
      if (Number.isInteger(got?.total)) total = got.total;
      for (const card of fresh) held.add(card.id);
      if (!fresh.length || got?.has_more === false) exhausted = true;
      append(fresh);
    } catch {
      failed = true;
    }
    loading = false;
    paintMore();
  }

  function expand() {
    if (hidden.length) {
      const batch = hidden;
      hidden = [];
      append(batch);
      paintMore();
      return undefined;
    }
    return loadMore();
  }

  function paintMore() {
    const left = Math.max(0, total - shown);
    const reachable = hidden.length > 0 || (canPage && !exhausted);
    const nodes = [];
    if (left > 0 && reachable) {
      // One button for the life of the listing, so keyboard focus survives a click.
      moreButton.textContent = loading ? t("chat.loadingMore") : t("chat.moreN", { count: left });
      moreButton.disabled = loading;
      moreButton.setAttribute("aria-busy", String(loading));
      nodes.push(moreButton);
      if (failed) nodes.push(el("span", { class: "chat__moreerror", role: "status", text: t("chat.error") }));
      if (href) nodes.push(el("a", { class: "chat__catalog", href, text: t("chat.openCatalog") }));
    } else if (left > 0 && href) {
      // Nothing more can be loaded here: say so, and send them to the catalog.
      nodes.push(
        el("a", { class: "chat__catalog", href, text: t("chat.moreInCatalog", { count: left }) }),
      );
    } else if (left <= 0 && href) {
      nodes.push(el("a", { class: "chat__catalog", href, text: t("chat.openCatalog") }));
    }
    slot.replaceChildren(...nodes);
    slot.hidden = nodes.length === 0;
  }
  paintMore();

  return el("div", { class: "chat__results" }, [grid, slot]);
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
          class: "chip",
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
  const mark = (button, on) => {
    button.setAttribute("aria-pressed", String(on));
    button.className = on
      ? "card-action card-action--plain card-action--on"
      : "card-action card-action--plain";
  };
  for (const [value, name, label] of [
    ["up", "thumbUp", t("chat.thumbsUp")],
    ["down", "thumbDown", t("chat.thumbsDown")],
  ]) {
    const button = el(
      "button",
      {
        type: "button",
        class: "card-action card-action--plain",
        disabled: !onVote,
        "aria-pressed": "false",
        "aria-label": label,
        title: label,
      },
      icon(name),
    );
    buttons.set(value, button);
    slot.append(button);
    if (!onVote) continue;
    button.addEventListener("click", async () => {
      failed.textContent = "";
      delete slot.dataset.error;
      const before = new Map([...buttons].map(([v, b]) => [v, b.getAttribute("aria-pressed")]));
      for (const [v, b] of buttons) {
        mark(b, v === value);
        b.disabled = true;
      }
      try {
        await onVote(value);
      } catch {
        for (const [v, b] of buttons) mark(b, before.get(v) === "true");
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
  {
    language,
    t,
    withFeedback = false,
    onRefine = null,
    onMore = null,
    onVote = null,
    actionsFor = null,
    // `{trace, enabled, open, onToggle}`: set only for an administrator with debug on.
    debug = null,
  },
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
        renderCards(item, language, t, { actionsFor, onMore }),
        renderRefineChips(item, t, onRefine),
      ]);
    }
    const body = renderText(item.text, item.links, known);
    if (item.kind === "heading") return el("h2", { class: "section__heading" }, body);
    const cls = item.kind === "why" ? "chat__why" : `chat__text chat__text--${item.kind ?? "answer"}`;
    return el("p", { class: cls }, body);
  });

  return el("article", { class: "chat__msg chat__msg--assistant" }, [
    ...parts,
    withFeedback ? renderFeedbackSlot(t, onVote) : null,
    debug ? renderDebug(debug.trace ?? null, { t, ...debug }) : null,
  ]);
}

/** A member's own message. */
export function renderUserMessage(text) {
  return el("div", { class: "chat__msg chat__msg--user" }, [el("p", { text })]);
}
