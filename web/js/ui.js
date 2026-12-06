/* DOM helpers and shared components.
 *
 * Everything builds nodes and assigns textContent. No template string ever
 * reaches innerHTML: catalog text comes from scraped sites and user-entered
 * search terms, and neither is trusted markup.
 */

import {
  currentSources,
  formatScore,
  formatVotes,
  scoreBand,
  scoreIsThin,
  sourceColorVar,
} from "./format.js";
import { displayName } from "./i18n.js";

/**
 * The mark on a service that lists only part of its catalog: nothing absent
 * from it can be taken to be missing from the service. Null when complete.
 */
export function partialBadge(source, t) {
  if (!source?.partial) return null;
  return el("span", {
    class: "badge badge--partial",
    text: t("source.partial"),
    title: t("source.partialHint"),
  });
}

/**
 * Create an element.
 *
 * `text` is assigned as a text node, so any markup in it stays literal.
 */
export function el(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  const { text, class: className, dataset, style, ...attributes } = options;

  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);

  for (const [key, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else {
      node.setAttribute(key, value === true ? "" : String(value));
    }
  }

  for (const [key, value] of Object.entries(dataset ?? {})) node.dataset[key] = value;
  for (const [key, value] of Object.entries(style ?? {})) node.style.setProperty(key, value);

  for (const child of [children].flat()) {
    if (child) node.append(child);
  }

  return node;
}

/** Replace an element's contents. */
export function replace(parent, ...children) {
  parent.replaceChildren(...children.flat().filter(Boolean));
}

/** A score pill, colour-banded, with the band also stated for screen readers. */
export function scorePill(score, { large = false, label = "", votes = null, t = null } = {}) {
  const band = scoreBand(score);
  // A score held up by a handful of people is shown faintly rather than
  // hidden: it is true, and a reader can weigh it, but it should not sit on a
  // card looking exactly like one two million people agreed on.
  const thin = scoreIsThin(score, votes);
  const classes = [
    "score",
    `score--${band}`,
    large ? "score--large" : "",
    thin ? "score--thin" : "",
  ].filter(Boolean);
  const why = thin && t ? t("score.thinVotes", { votes: formatVotes(votes) || votes }) : "";
  const described = [label, why].filter(Boolean).join(" - ");
  return el("span", {
    class: classes.join(" "),
    text: formatScore(score),
    title: described || label,
    "aria-label": described ? `${described}: ${formatScore(score)}` : undefined,
  });
}

/**
 * The colour spine: one segment per service currently offering the title.
 *
 * Decorative on its own - the same information is in the offer list and the
 * card's accessible label - so it is hidden from assistive technology.
 */
export function spine(sourceKeys) {
  if (!sourceKeys.length) return null;

  return el(
    "div",
    { class: "spine", "aria-hidden": "true" },
    sourceKeys.map((key) =>
      el("span", {
        class: "spine__segment",
        style: { "--source-color": sourceColorVar(key) },
      }),
    ),
  );
}

/**
 * The small print under a figure: what it is, and how many voted for it.
 *
 * The name is what tells two figures apart, so it is only worth the room when
 * there are two of them - under a lone score it repeats the mark above it,
 * which is a chip saying "IMDb" twice about one number.
 */
export function scoreCaption(score, { named, language } = {}) {
  return [named ? score.provider_name : "", formatVotes(score.vote_count, language)]
    .filter(Boolean)
    .join(" · ");
}

/**
 * One service's chip: its mark, and every figure it reported.
 *
 * A service rather than a score. Rotten Tomatoes measures critics and the
 * crowd separately and Seret does the same, and as two chips apiece they read
 * as two sites disagreeing - on a page whose whole business is telling raters
 * apart. One chip with two numbers is what both sites show on their own pages.
 *
 * Nothing here knows the name of a provider. The mark, the name, the labels
 * and the order all arrive in the payload, written by the plugin that produced
 * the scores; a provider added tomorrow gets a chip without this file changing.
 */
export function ratingChip(group, language) {
  const scores = group.scores ?? [];
  if (!scores.length) return null;

  // The mark replaces the name rather than joining it: both would say the same
  // thing twice, and the chip is small. Hidden from assistive technology
  // because the link's own label already names the service.
  const mark = group.logo_url
    ? el("img", {
        class: "rating__logo",
        src: group.logo_url,
        alt: "",
        "aria-hidden": "true",
        loading: "lazy",
        decoding: "async",
      })
    : el("span", { class: "rating__provider", text: group.name });

  const figures = scores.map((score) => {
    const caption = scoreCaption(score, { named: scores.length > 1, language });
    return el("span", { class: "rating__score" }, [
      el("span", { class: "rating__value", text: score.score_display }),
      caption ? el("span", { class: "rating__caption", text: caption }) : null,
    ]);
  });

  const children = [mark, el("span", { class: "rating__scores" }, figures)];
  const label = `${group.name}: ${scores
    .map((score) => `${score.provider_name} ${score.score_display}`)
    .join(", ")}`;

  if (!group.url) {
    return el("li", {}, el("span", { class: "rating", "aria-label": label }, children));
  }

  return el(
    "li",
    {},
    el(
      "a",
      {
        class: "rating",
        href: group.url,
        rel: "noopener noreferrer",
        target: "_blank",
        "aria-label": label,
      },
      children,
    ),
  );
}

/** A designed empty or error state, never a bare message. */
export function stateBlock({ title, body, actionLabel, onAction }) {
  return el("div", { class: "state", role: "status" }, [
    el("div", { class: "state__mark", "aria-hidden": "true" }),
    el("p", { class: "state__title", text: title }),
    body ? el("p", { class: "state__body", text: body }) : null,
    actionLabel
      ? el("button", { class: "button", type: "button", onClick: onAction, text: actionLabel })
      : null,
  ]);
}

const SVG_NS = "http://www.w3.org/2000/svg";

/**
 * The line art for the two lists, on a 24-unit grid.
 *
 * A bookmark for the one you mean to get to and an eye for the one you already
 * have is what the services that track both concepts settled on - Letterboxd
 * and JustWatch both draw it this way, and IMDb's watchlist is a bookmark.
 * Each says which list it is; a tick or a plus only says on or off, which is a
 * thing to know about a control rather than a name for one.
 */
const ICONS = {
  // The ribbon with its notch cut out of the bottom edge.
  bookmark: ["M6 3.5h12v17l-6-3.6-6 3.6z"],
  // Lid, then pupil. Drawn as two strokes so it reads at 16px.
  eye: [
    "M2 12s3.8-6.5 10-6.5S22 12 22 12s-3.8 6.5-10 6.5S2 12 2 12z",
    "M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z",
  ],
  // The account row's pages. Three rules and their bullets, for my list.
  list: ["M9 6h11M9 12h11M9 18h11", "M4.5 6h.01M4.5 12h.01M4.5 18h.01"],
  // Three sliders rather than a gear: at 18px a gear's teeth are a smudge.
  settings: ["M5 20v-6M5 10V4M12 20v-8M12 8V4M19 20v-4M19 12V4", "M3 14h4M10 8h4M17 16h4"],
  // A shield, for the page only an administrator gets.
  manage: ["M12 3.5l7 2.6v5.4c0 4.4-3 7.6-7 9-4-1.4-7-4.6-7-9V6.1z"],
  // A door with the arrow leaving through it.
  signOut: ["M9.5 20.5H6a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2h3.5", "M15.5 16.5 20 12l-4.5-4.5M20 12H9.5"],
  // The note's toolbar. Two links of a chain.
  link: [
    "M10 13.5a4 4 0 0 0 5.7.3l3-3a4 4 0 0 0-5.7-5.6l-1.2 1.2",
    "M14 10.5a4 4 0 0 0-5.7-.3l-3 3a4 4 0 0 0 5.7 5.6l1.2-1.2",
  ],
  // Lines held to the right edge, and an arrow leaving leftward: right to
  // left. Its mirror is left to right. Neither flips with the page, because
  // each one means a direction rather than "forward".
  rtl: ["M8 5h12M12 9h8M8 13h12", "M20 19H5M8 16l-3 3 3 3"],
  ltr: ["M4 5h12M4 9h8M4 13h12", "M4 19h15M16 16l3 3-3 3"],
  smile: [
    "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z",
    "M8.5 14.5c.9 1.2 2.1 1.8 3.5 1.8s2.6-.6 3.5-1.8",
    "M9 9.5h.01M15 9.5h.01",
  ],
  // Thumbs for a vote on a chat answer: one hand, and its mirror.
  thumbUp: ["M7 11v9H4v-9z", "M7 11l4-7a2 2 0 0 1 2 2v4h5.5a2 2 0 0 1 2 2.3l-1 6a2 2 0 0 1-2 1.7H7"],
  thumbDown: ["M7 13V4H4v9z", "M7 13l4 7a2 2 0 0 0 2-2v-4h5.5a2 2 0 0 0 2-2.3l-1-6A2 2 0 0 0 17.5 4H7"],
  download: ["M12 4v11M7.5 10.5 12 15l4.5-4.5", "M5 19.5h14"],
};

/**
 * An inline icon, built node by node.
 *
 * createElementNS rather than markup in a string: this file never hands
 * anything to innerHTML, and an SVG is not the place to make the first
 * exception.
 */
export function icon(name, { title = "" } = {}) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("class", "icon");
  // The button beside it carries the name; a second copy would read it twice.
  svg.setAttribute("aria-hidden", "true");
  if (title) svg.setAttribute("title", title);

  for (const d of ICONS[name] ?? []) {
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

/** Placeholder cards, so a loading grid has the shape of the real one. */
export function skeletonCards(count = 12) {
  return Array.from({ length: count }, () =>
    el("li", {}, el("div", { class: "card" }, el("div", { class: "card__poster skeleton" }))),
  );
}


/* How many posters load eagerly: roughly one screenful, so the grid paints
 * without racing to fetch everything below the fold. */
const EAGER_IMAGES = 12;

/**
 * One title in a grid: poster, name, year and score.
 *
 * `actions` is an optional node laid over the poster's corner. It is a sibling
 * of the card rather than a child: the card is one big anchor, and a button
 * inside an anchor is neither valid nor clickable - the link swallows it.
 */
export function titleCard(title, language, index = 0, actions = null, t = null) {
  const name = displayName(title, language);
  const eager = index < EAGER_IMAGES;
  const poster = title.poster_url
    ? el("img", {
        src: title.poster_url,
        alt: "",
        decoding: "async",
        loading: eager ? "eager" : "lazy",
        fetchpriority: eager ? "high" : "low",
      })
    : el("div", { class: "card__placeholder", text: name.slice(0, 1), "aria-hidden": "true" });

  return el("li", { class: actions ? "card-slot" : "" }, [
    el("a", { class: "card", href: `#/title/${title.id}` }, [
      el("div", { class: "card__poster" }, [
        poster,
        spine(currentSources(title.availability)),
        // A member's addition: watched somewhere no service is tracked, so
        // nothing here says where it could be watched tonight.
        title.user_added && t
          ? el("span", { class: "card__badge", text: t("card.userAdded") })
          : null,
      ]),
      el("span", { class: "card__title", text: name }),
      el("span", { class: "card__meta" }, [
        title.year ? el("span", { text: String(title.year) }) : null,
        scorePill(title.score, { votes: title.score_votes, t }),
      ]),
    ]),
    actions,
  ]);
}


/**
 * Which sentences the wall says, given how the last sign-in ended.
 *
 * Separated from the rendering so the decision can be tested: which of the two
 * people is looking at this wall is the whole of it, and getting it wrong is
 * how a refusal came to read as success.
 */
export function wallCopy(outcome) {
  const refused = outcome === "not_invited";
  return {
    refused,
    title: refused ? "members.refusedTitle" : "members.wallTitle",
    body: refused ? "members.refusedBody" : "members.wallBody",
    action: refused ? "auth.tryAnotherAccount" : "auth.signInWith",
  };
}
