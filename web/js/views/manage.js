/* `#/manage` - the operator's tab: is the catalog alright, and if not, why.
 *
 * Three panels behind one route. Overview answers "is anything wrong" in the
 * time it takes to look at it; runs answers "what happened last night"; the
 * review queue is where the answer to "why is this listing missing" gets acted
 * on, and it lives in its own module because triage is a different job from
 * reading dials.
 *
 * The tab is hidden from anybody the server does not consider an administrator,
 * and every endpoint behind it 404s for them regardless. Both, so neither has
 * to be the only one that is right.
 */

import {
  getAdminChatOverview,
  getAdminStats,
  getRun,
  inviteMember,
  listAdminChatMembers,
  listAdminSources,
  listMembers,
  listAdditions,
  listRuns,
  removeAddition,
  removeMember,
  setChatQuota,
  setMemberRole,
  setSourceEnabled,
} from "../api.js";
import { formatDate } from "../format.js";
import { displayName } from "../i18n.js";
import { el, partialBadge, replace, stateBlock } from "../ui.js";
import { createReviewView } from "./review.js";

const RUNS_PAGE_SIZE = 25;

const TABS = [
  { key: "overview", label: "manage.tab.overview" },
  { key: "runs", label: "manage.tab.runs" },
  { key: "review", label: "manage.tab.review" },
  { key: "members", label: "manage.tab.members" },
  { key: "additions", label: "manage.tab.additions" },
  { key: "chat", label: "manage.tab.chat" },
];

export function createManageView({ mount, app, router }) {
  const review = createReviewView({ app, router });

  return async function render(route) {
    const { t, user } = app.get();

    if (!user?.is_admin) {
      // The same answer the API gives: this is not yours. Not an error state -
      // nothing went wrong, it is simply somebody else's page.
      replace(
        mount,
        el(
          "div",
          { class: "shell" },
          stateBlock({
            title: t("manage.denied"),
            body: t("manage.deniedBody"),
            actionLabel: t("mylist.browse"),
            onAction: () => router.navigate("home"),
          }),
        ),
      );
      return null;
    }

    const params = new URLSearchParams(route.search);
    const tab = TABS.find((entry) => entry.key === params.get("tab")) ?? TABS[0];

    const panel = el("section", { class: "manage__panel" });
    replace(
      mount,
      el("div", { class: "shell" }, [
        el("h1", { class: "page__title", text: t("manage.title") }),
        tabStrip(tab, t, router),
        panel,
      ]),
    );

    if (tab.key === "review") return review.mount(panel, params);
    if (tab.key === "runs") return runsPanel(panel, { t, app, params, router });
    if (tab.key === "members") return membersPanel(panel, { t, user });
    if (tab.key === "chat") return chatPanel(panel, { t });
    if (tab.key === "additions") return additionsPanel(panel, { t, app });
    return overviewPanel(panel, { t, app });
  };
}

function tabStrip(current, t, router) {
  return el(
    "div",
    { class: "tabs", role: "tablist" },
    TABS.map((tab) =>
      el("button", {
        class: `tab${tab.key === current.key ? " tab--on" : ""}`,
        type: "button",
        role: "tab",
        "aria-selected": String(tab.key === current.key),
        text: t(tab.label),
        onClick: () => router.navigate("manage", [], `tab=${tab.key}`),
      }),
    ),
  );
}

/* -- percentages ----------------------------------------------------------- */

/** Where a completeness figure sits: green above 95, amber above 75, red below. */
export function percentBand(percent) {
  if (percent === null || percent === undefined) return "none";
  if (percent > 95) return "good";
  if (percent > 75) return "warn";
  return "bad";
}

/**
 * A share of a whole, or null when there is no whole to take a share of.
 *
 * A source with nothing in it has no completeness - not 0%, which would read
 * as "everything is missing" and colour the row red for a service that has
 * simply never synced.
 */
export function share(part, whole) {
  return whole > 0 ? (part / whole) * 100 : null;
}

/**
 * A percentage as somebody reads it.
 *
 * Whole numbers, because a dashboard is read at a glance - except below ten,
 * where rounding 0.7% to 1% triples it and rounding it to 0% hides a queue
 * that is not empty.
 *
 * Neither end is allowed to round to its bound. A source with three listings
 * still queued is 99.91% cleared, and a column reading "100%" over a queue that
 * is not empty is the one number on this page nobody would think to check.
 */
export function formatPercent(percent) {
  if (percent === null || percent === undefined) return "—";
  if (percent >= 100) return "100%";
  if (percent > 99) return "99%";
  if (percent <= 0) return "0%";
  if (percent < 0.1) return "<0.1%";
  return percent < 10 ? `${percent.toFixed(1)}%` : `${Math.round(percent)}%`;
}

/* -- overview -------------------------------------------------------------- */

async function overviewPanel(panel, { t, app }) {
  replace(panel, el("p", { class: "muted", text: t("results.searching") }));

  let stats;
  let sources;
  try {
    [stats, sources] = await Promise.all([getAdminStats(), listAdminSources()]);
  } catch (error) {
    replace(
      panel,
      stateBlock({
        title: t("error.title"),
        body: error?.detail || t("error.body"),
      }),
    );
    return null;
  }

  const { language } = app.get();
  replace(panel, [
    statStrip(stats, { t }),
    sourcesTable(sources, { t, language }),
    // Last, because it is the least urgent thing on the page. The dials and the
    // sources answer "is anything wrong right now"; this answers "where do the
    // scores come from", which is worth knowing and rarely worth hurrying to.
    scoringTable(stats.scoring ?? [], { t, titleCount: stats.title_count }),
  ]);
  return null;
}

function statStrip(stats, { t }) {
  const stale = stats.sources_stale > 0;

  // Three of these are completeness rather than counts, and completeness is
  // what the colours are for. Each is stated in the direction where more is
  // better - a catalog 3% short of posters is 97% covered, and colouring the
  // 3 would paint a healthy figure red.
  const withPoster = stats.title_count - stats.titles_missing_poster;
  const cleared = stats.reviews_total - stats.pending_reviews;

  const tiles = [
    { label: t("manage.stat.titles"), value: stats.title_count },
    {
      label: t("manage.stat.scored"),
      percent: share(stats.titles_with_score, stats.title_count),
      count: t("manage.stat.ofTitles", {
        count: stats.titles_with_score,
        total: stats.title_count,
      }),
    },
    {
      label: t("manage.stat.withPoster"),
      percent: share(withPoster, stats.title_count),
      count: t("manage.stat.missing", { count: stats.titles_missing_poster }),
    },
    {
      label: t("manage.stat.queueCleared"),
      percent: share(cleared, stats.reviews_total),
      count: t("manage.stat.waiting", { count: stats.pending_reviews }),
    },
    { label: t("manage.stat.people"), value: stats.people_count },
    { label: t("manage.stat.available"), value: stats.titles_available },
    { label: t("manage.stat.offers"), value: stats.current_offers },
    {
      label: t("manage.stat.stale"),
      value: t("manage.staleOf", {
        stale: stats.sources_stale,
        total: stats.sources_total,
      }),
      warn: stale,
    },
  ];

  return el(
    "ul",
    { class: "stats" },
    tiles.map((tile) => statTile(tile)),
  );
}

function statTile(tile) {
  const isPercent = tile.percent !== undefined;
  // A tile holding a date or a ratio is not a headline number, and set at the
  // same size it wraps to three lines and stretches every tile in the row.
  const asText = !isPercent && typeof tile.value !== "number";

  return el(
    "li",
    {
      class: ["stat", tile.warn ? "stat--warn" : "", asText ? "stat--text" : ""]
        .filter(Boolean)
        .join(" "),
    },
    [
      el("span", {
        class: isPercent
          ? `stat__value stat__value--${percentBand(tile.percent)}`
          : "stat__value",
        text: isPercent ? formatPercent(tile.percent) : String(tile.value),
      }),
      el("span", { class: "stat__label", text: tile.label }),
      // The figure the percentage was taken from. A share with no numbers
      // behind it is a number nobody can check.
      tile.count ? el("span", { class: "stat__count", text: tile.count }) : null,
    ],
  );
}

/**
 * Whether a scoring mix has any scoring in it.
 *
 * A catalog nobody has enriched yet returns every rater with a null share,
 * which as a table is a column of dashes that looks like a broken panel rather
 * than an empty one. Told apart because the two want different words.
 */
export function mixIsEmpty(scoring) {
  return !scoring?.length || scoring.every((row) => row.share === null || row.share === undefined);
}

/** How wide a share bar is drawn, as a share of the largest one on the table.
 *
 * Of the largest rather than of the whole: the biggest contributor is rarely
 * near 100%, and bars measured against a bound nothing reaches are all stub
 * length, which is the one thing a bar is there to avoid. The number beside it
 * is still the real share, so nothing is being overstated - the bar is the
 * comparison and the number is the fact.
 */
export function barWidth(share, largest) {
  if (share === null || share === undefined || !largest) return 0;
  return (share / largest) * 100;
}

function scoringTable(scoring, { t, titleCount }) {
  const heading = el("h2", { class: "panel__title", text: t("manage.scoring") });

  if (mixIsEmpty(scoring)) {
    return el("section", { class: "panel" }, [
      heading,
      el("p", { class: "muted", text: t("manage.scoring.empty") }),
    ]);
  }

  const largest = Math.max(...scoring.map((row) => row.share ?? 0));
  const columns = [
    t("manage.col.provider"),
    t("manage.col.share"),
    t("manage.col.weight"),
    t("manage.col.covered"),
  ];

  return el("section", { class: "panel" }, [
    heading,
    el("p", { class: "panel__note", text: t("manage.scoring.blurb") }),
    el(
      "div",
      { class: "table-scroll" },
      el("table", { class: "sources scoring" }, [
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            columns.map((name, index) =>
              el("th", { scope: "col", class: index === 0 ? "" : "num", text: name }),
            ),
          ),
        ),
        el(
          "tbody",
          {},
          scoring.map((row) => scoringRow(row, { t, titleCount, largest })),
        ),
      ]),
    ),
  ]);
}

function scoringRow(row, { t, titleCount, largest }) {
  return el("tr", {}, [
    el("td", {}, [
      el("span", { class: "source__name", text: row.provider_name }),
      el("span", { class: "source__key", text: row.provider }),
      row.is_israeli ? el("span", { class: "badge", text: t("manage.scoring.israeli") }) : null,
      row.titles_rated === 0
        ? el("span", { class: "badge badge--warn", text: t("manage.scoring.unused") })
        : null,
    ]),
    // First of the numbers, because it is the answer and the weight beside it
    // is only one of the two inputs to it - and on a narrow screen the leading
    // columns are the ones that survive.
    //
    // Deliberately not banded like the completeness columns are. A share is not
    // a score out of a hundred - 8% is not "bad", it is how much of the answer
    // this rater supplied - and colouring it red would be an opinion the data
    // does not support.
    el("td", { class: "num" }, [
      el("span", { class: "pct", text: formatPercent(row.share) }),
      el("span", {
        class: "mix__bar",
        "aria-hidden": "true",
        style: { "--fill": `${barWidth(row.share, largest)}%` },
      }),
    ]),
    // The weight as it is written in the configuration file. Not a percentage
    // of anything: the weights are relative to each other and need not add up.
    el("td", { class: "num" }, el("span", { class: "pct", text: formatWeight(row.weight) })),
    percentCell(row.titles_rated, titleCount),
  ]);
}

/** A weight as the configuration file writes it: 3, not 3.0, but 1.5 stays 1.5. */
function formatWeight(weight) {
  if (weight === null || weight === undefined) return "—";
  return Number.isInteger(weight) ? String(weight) : String(Number(weight.toFixed(2)));
}

function sourcesTable(sources, { t, language }) {
  const columns = [
    t("manage.col.source"),
    t("manage.col.titles"),
    t("manage.col.poster"),
    t("manage.col.score"),
    t("manage.col.queue"),
    t("manage.col.enriched"),
    t("manage.source.lastSync"),
    t("manage.source.enabled"),
  ];

  return el("section", { class: "panel" }, [
    el("h2", { class: "panel__title", text: t("manage.sources") }),
    // Its own scroller: eight columns do not fit a phone, and a table that
    // widens the page makes every other panel scroll sideways with it.
    el(
      "div",
      { class: "table-scroll" },
      el("table", { class: "sources" }, [
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            columns.map((name, index) =>
              el("th", { scope: "col", class: index === 0 ? "" : "num", text: name }),
            ),
          ),
        ),
        el(
          "tbody",
          {},
          sources.map((source) => sourceRow(source, { t, language })),
        ),
      ]),
    ),
  ]);
}

/** A completeness cell: the share, coloured, with its own numerator beneath. */
function percentCell(part, whole, { title = "" } = {}) {
  const percent = share(part, whole);
  return el("td", { class: "num", title }, [
    el("span", {
      class: `pct pct--${percentBand(percent)}`,
      text: formatPercent(percent),
    }),
    percent === null ? null : el("span", { class: "pct__of", text: String(part) }),
  ]);
}

function sourceRow(source, { t, language }) {
  // Three things can decide this - an operator, the config file, the plugin's
  // own default - and the row can honestly distinguish only the first from the
  // other two. It used to claim "from the config file" about sources the file
  // had never heard of.
  const status = el("span", {
    class: "source__note",
    text: source.enabled === null ? t("manage.source.fromConfig") : t("manage.source.override"),
  });

  // Built whether or not it applies yet, so flipping the switch has something
  // to reveal without the row being rebuilt around it.
  const queued = el("span", {
    class: "badge badge--busy",
    text: t("manage.source.queued"),
    hidden: !source.backfill_requested_at,
  });

  const toggle = el("input", {
    class: "switch",
    type: "checkbox",
    role: "switch",
    checked: source.effective_enabled,
    "aria-label": `${source.name}: ${t("manage.source.enabled")}`,
  });

  toggle.addEventListener("change", async (event) => {
    const input = event.currentTarget;
    input.disabled = true;
    try {
      const updated = await setSourceEnabled(source.key, input.checked);
      // The server decides whether switching this on queued a pull, so the
      // badge follows its answer rather than the checkbox's.
      queued.hidden = !updated.backfill_requested_at;
      // Believe the server, not the checkbox: it folds the config file and the
      // override together and the answer can differ from what was clicked.
      input.checked = updated.effective_enabled;
      status.textContent =
        updated.enabled === null ? t("manage.source.fromConfig") : t("manage.source.override");
    } catch {
      input.checked = !input.checked;
      status.textContent = t("error.title");
    } finally {
      input.disabled = false;
    }
  });

  const badges = [
    // First, because it explains the row: a source waiting on its first pull
    // has no coverage yet, and every other figure on it reads as alarming
    // until this says why.
    queued,
    partialBadge(source, t),
    source.stale ? el("span", { class: "badge badge--warn", text: t("manage.source.stale") }) : null,
    source.active ? null : el("span", { class: "badge", text: t("manage.source.retired") }),
  ].filter(Boolean);

  // A parked listing is not one of this source's titles yet - it is a listing
  // waiting to become one - so the share is of everything it has offered us.
  const seen = source.title_count + source.pending_reviews;

  return el("tr", {}, [
    el("td", {}, [
      el("span", { class: "source__name", text: source.name }),
      el("span", { class: "source__key", text: source.key, dir: "ltr" }),
      ...badges,
    ]),
    el("td", { class: "num source__count", text: String(source.title_count) }),
    percentCell(source.titles_with_poster, source.title_count),
    percentCell(source.titles_with_score, source.title_count),
    // Cleared rather than waiting, so more is better here as it is everywhere
    // else in the row and one colour scale reads the same across all of them.
    percentCell(source.title_count, seen, {
      title: t("manage.source.waitingCount", { count: source.pending_reviews }),
    }),
    percentCell(source.titles_enriched, source.title_count),
    el("td", {
      class: "num source__synced",
      text: source.last_sync_at ? formatDate(source.last_sync_at, language) : t("manage.stat.never"),
    }),
    el("td", { class: "num" }, el("div", { class: "source__switch" }, [toggle, status])),
  ]);
}

/* -- runs ------------------------------------------------------------------ */

async function runsPanel(panel, { t, app, params, router }) {
  const source = params.get("source") ?? "";
  const status = params.get("status") ?? "";

  replace(panel, el("p", { class: "muted", text: t("results.searching") }));

  let page;
  try {
    page = await listRuns({ source, status }, { pageSize: RUNS_PAGE_SIZE });
  } catch (error) {
    replace(
      panel,
      stateBlock({
        title: t("error.title"),
        body: error?.detail || t("error.body"),
      }),
    );
    return null;
  }

  if (!page.items.length) {
    replace(panel, stateBlock({ title: t("manage.runs.empty") }));
    return null;
  }

  const { language } = app.get();
  replace(panel, [
    runFilters({ t, source, status, router }),
    el(
      "ul",
      { class: "runs" },
      page.items.map((run) => runRow(run, { t, language })),
    ),
  ]);
  return null;
}

function runFilters({ t, source, status, router }) {
  const go = (next) => {
    const params = new URLSearchParams({ tab: "runs" });
    if (next.source) params.set("source", next.source);
    if (next.status) params.set("status", next.status);
    router.navigate("manage", [], params.toString());
  };

  const statuses = ["", "ok", "failed", "crashed", "aborted_suspicious"];
  return el(
    "div",
    { class: "chips" },
    statuses.map((value) =>
      el("button", {
        class: "chip",
        type: "button",
        "aria-pressed": String(value === status),
        text: value ? value.replace(/_/g, " ") : t("manage.runs.all"),
        onClick: () => go({ source, status: value }),
      }),
    ),
  );
}

function runRow(run, { t, language }) {
  const body = el("div", { class: "run__log-slot" });
  const toggle = run.has_log
    ? el("button", {
        class: "button button--quiet",
        type: "button",
        text: t("manage.runs.showLog"),
        "aria-expanded": "false",
        onClick: (event) => toggleLog(event.currentTarget, body, run.id, t),
      })
    : el("span", { class: "muted", text: t("manage.runs.noLog") });

  return el("li", { class: `run run--${run.status}` }, [
    el("div", { class: "run__head" }, [
      el("span", { class: "run__phase", text: run.phase }),
      el("span", {
        class: "run__source",
        text: run.source_key ?? "-",
        dir: "ltr",
      }),
      el("span", {
        class: `badge badge--${run.status}`,
        text: run.status.replace(/_/g, " "),
      }),
      el("span", {
        class: "run__when",
        text: formatDate(run.started_at, language),
      }),
      el("span", {
        class: "run__took",
        text: run.duration_seconds == null ? "—" : `${Math.round(run.duration_seconds)}s`,
      }),
      toggle,
    ]),
    statLine(run.stats),
    body,
  ]);
}

/**
 * A run's own tally, flattened into label/value pairs.
 *
 * A tally is not flat. `by_enricher` and `matched_by` are maps - which
 * enricher wrote what, how each title was matched - and both were rendering as
 * `[object Object]`, which is the one thing a number panel must never say.
 * They flatten one level, so "by enricher · tmdb" is its own figure.
 *
 * `errors` is a list, and was being dropped entirely. It becomes a count: the
 * strings themselves belong in the log, which is a click away, and a stat line
 * that swallows the word "errors" is worse than one that is merely terse.
 *
 * Empty maps and empty lists are left out. A clean run should read as a clean
 * run, not as a row of zeroes.
 *
 * Exported for its own tests; nothing else calls it.
 */
export function statEntries(stats) {
  const entries = [];

  for (const [key, value] of Object.entries(stats ?? {})) {
    const label = key.replace(/_/g, " ");

    if (value === null || value === undefined) continue;

    if (Array.isArray(value)) {
      // Some tallies already record the count beside the list - the sync and
      // enrich ones pair `errors` with `error_count`, singular. Saying
      // "errors 2" next to "error count 2" is noise, so the singular form is
      // checked as well as the plain one.
      const counted = `${key}_count` in stats || `${key.replace(/s$/, "")}_count` in stats;
      if (value.length && !counted) entries.push([label, String(value.length)]);
      continue;
    }

    if (typeof value === "object") {
      for (const [inner, count] of Object.entries(value)) {
        entries.push([`${label} · ${inner}`, String(count)]);
      }
      continue;
    }

    entries.push([label, String(value)]);
  }

  return entries;
}

function statLine(stats) {
  const entries = statEntries(stats);
  if (!entries.length) return null;

  return el(
    "ul",
    { class: "run__stats" },
    entries.map(([label, value]) =>
      el("li", {}, [
        el("span", { class: "run__stat-key", text: label }),
        el("span", { class: "run__stat-value", text: value }),
      ]),
    ),
  );
}

async function toggleLog(button, slot, runId, t) {
  if (slot.firstChild) {
    replace(slot);
    button.textContent = t("manage.runs.showLog");
    button.setAttribute("aria-expanded", "false");
    return;
  }

  button.disabled = true;
  try {
    const detail = await getRun(runId);
    replace(
      slot,
      // Always ltr: a log is timestamps, logger names and source keys, and in
      // an RTL page the browser would otherwise reorder every line that starts
      // with one and ends with a Hebrew title.
      el("pre", {
        class: "log",
        dir: "ltr",
        tabindex: "0",
        text: detail.log ?? "",
      }),
    );
    button.textContent = t("manage.runs.hideLog");
    button.setAttribute("aria-expanded", "true");
  } catch (error) {
    replace(slot, el("p", { class: "muted", text: error?.detail || t("error.body") }));
  } finally {
    button.disabled = false;
  }
}


/* Who may sign in.
 *
 * The list an instance is actually governed by, so it says where each row came
 * from: an address named in the configuration file cannot be edited here, and
 * offering a button that the server will refuse is worse than not offering one.
 */
async function membersPanel(panel, { t, user }) {
  let rows;
  try {
    rows = await listMembers();
  } catch (error) {
    replace(
      panel,
      stateBlock({
        title: t("error.title"),
        body: error?.detail || t("error.body"),
      }),
    );
    return null;
  }

  const problem = el("p", { class: "form__problem", role: "alert" });
  const table = el("div", { class: "members" });
  let chat = new Map();

  /* The chat quota of each member, by address. Chat switched off answers 404,
   * and then there is simply no control. */
  async function loadChat() {
    try {
      chat = chatByEmail(await listAdminChatMembers());
    } catch {
      chat = new Map();
    }
  }

  const draw = (current) => {
    replace(
      table,
      current.length
        ? current.map((row) =>
            memberRow(row, { t, user, refresh, problem, chat: chat.get(row.email) }),
          )
        : el("p", { class: "state__body", text: t("members.none") }),
    );
  };

  async function refresh() {
    problem.textContent = "";
    try {
      const [current] = await Promise.all([listMembers(), loadChat()]);
      draw(current);
    } catch (error) {
      problem.textContent = error?.detail || t("error.body");
    }
  }

  await loadChat();
  draw(rows);
  replace(panel, [
    el("h2", { class: "section__heading", text: t("members.title") }),
    el("p", { class: "state__body", text: t("members.explain") }),
    inviteForm({ t, refresh, problem }),
    problem,
    table,
  ]);
  return null;
}

function inviteForm({ t, refresh, problem }) {
  const email = el("input", {
    class: "input",
    type: "email",
    name: "email",
    required: true,
    placeholder: t("members.emailPlaceholder"),
    "aria-label": t("members.email"),
  });
  const role = el("select", { class: "input", name: "role", "aria-label": t("members.role") }, [
    el("option", { value: "member", text: t("members.roleMember") }),
    el("option", { value: "admin", text: t("members.roleAdmin") }),
  ]);

  return el(
    "form",
    {
      class: "members__invite",
      onSubmit: async (event) => {
        event.preventDefault();
        problem.textContent = "";
        try {
          await inviteMember(email.value.trim(), role.value);
          email.value = "";
          await refresh();
        } catch (error) {
          problem.textContent = error?.detail || t("members.inviteFailed");
        }
      },
    },
    [email, role, el("button", { class: "button", type: "submit", text: t("members.invite") })],
  );
}

/* One address, and what can be done about it.
 *
 * Two rows carry no buttons: one named in the configuration file, which this
 * page cannot change, and your own, because removing yourself from the list you
 * are reading is a way to lose an instance rather than a feature. */
function memberRow(row, { t, user, refresh, problem, chat = null }) {
  const isSelf = row.email === (user?.email ?? "").toLowerCase();
  const act = async (run) => {
    problem.textContent = "";
    try {
      await run();
      await refresh();
    } catch (error) {
      problem.textContent = error?.detail || t("error.body");
    }
  };

  return el("div", { class: "members__row" }, [
    el("span", { class: "members__email", text: row.email }),
    el("span", {
      class: `members__role members__role--${row.role}`,
      text: row.role === "admin" ? t("members.roleAdmin") : t("members.roleMember"),
    }),
    row.from_config
      ? el("span", { class: "members__note", text: t("members.fromConfig") })
      : isSelf
        ? el("span", { class: "members__note", text: t("members.you") })
        : el("span", { class: "members__actions" }, [
            el("button", {
              class: "button button--quiet",
              type: "button",
              text: row.role === "admin" ? t("members.demote") : t("members.promote"),
              onClick: () =>
                act(() => setMemberRole(row.email, row.role === "admin" ? "member" : "admin")),
            }),
            el("button", {
              class: "button button--quiet",
              type: "button",
              text: t("members.remove"),
              onClick: () => act(() => removeMember(row.email)),
            }),
          ]),
    chat && !isSelf ? quotaControl(chat, { t, act, email: row.email, problem }) : null,
  ]);
}

/** Chat members keyed by lowercase address. */
export function chatByEmail(list) {
  return new Map((list ?? []).map((entry) => [String(entry.email).toLowerCase(), entry]));
}

/* The daily chat turns of one member: a number, "block" (0) or back to the default. */
function quotaControl(chat, { t, act, email, problem }) {
  const who = { email };
  const input = el("input", {
    class: "input input--narrow",
    type: "number",
    min: "0",
    step: "1",
    value: chat.override ?? "",
    placeholder: String(chat.quota),
    "aria-label": t("chatadmin.quotaInput", who),
  });
  const save = (quota) => act(() => setChatQuota(chat.user_id, quota));
  return el("span", { class: "members__chat" }, [
    el("span", {
      class: `members__note${chat.quota === 0 ? " members__note--blocked" : ""}`,
      text:
        chat.quota === 0
          ? t("chatadmin.blocked")
          : t("chatadmin.quota", { used: chat.turns_today, quota: chat.quota }),
    }),
    input,
    el("button", {
      class: "button button--quiet",
      type: "button",
      text: t("chatadmin.save"),
      "aria-label": `${t("chatadmin.save")}: ${email}`,
      onClick: () => {
        const value = Number.parseInt(input.value, 10);
        if (Number.isInteger(value) && value >= 0) {
          problem.textContent = "";
          save(value);
        } else {
          problem.textContent = t("chatadmin.quotaInvalid");
        }
      },
    }),
    el("button", {
      class: "button button--quiet",
      type: "button",
      text: t("chatadmin.block"),
      "aria-label": `${t("chatadmin.block")}: ${email}`,
      onClick: () => save(0),
    }),
    el("button", {
      class: "button button--quiet",
      type: "button",
      text: t("chatadmin.reset"),
      "aria-label": `${t("chatadmin.reset")}: ${email}`,
      onClick: () => save(null),
    }),
  ]);
}

/* Chat in numbers: how turns end, how fast, the line, the model, 👍. Aggregates
 * only; the server has no route that returns what anybody wrote. */
async function chatPanel(panel, { t }) {
  let overview;
  try {
    overview = await getAdminChatOverview();
  } catch (error) {
    replace(
      panel,
      stateBlock({
        title: error?.status === 404 ? t("chatadmin.off") : t("error.title"),
        body: error?.status === 404 ? "" : error?.detail || t("error.body"),
      }),
    );
    return null;
  }
  const seconds = (value) => (value === null || value === undefined ? "–" : `${value.toFixed(1)} s`);
  const pair = (spread) => `${seconds(spread.p50)} / ${seconds(spread.p95)}`;
  const tile = (label, value) =>
    el("div", { class: "stat" }, [
      el("div", { class: "stat__value", text: String(value) }),
      el("div", { class: "stat__label", text: label }),
    ]);
  const rate = overview.feedback.up_rate;
  const outcomes = [...new Set(overview.per_day.flatMap((day) => Object.keys(day.outcomes)))].sort();

  replace(panel, [
    el("h2", { class: "section__heading", text: t("chatadmin.title") }),
    el("p", { class: "state__body", text: t("chatadmin.explain") }),
    el("div", { class: "stats" }, [
      tile(
        t("chatadmin.profile"),
        `${overview.profile_label} · ${overview.runtime_up ? t("chatadmin.runtimeUp") : t("chatadmin.runtimeDown")}`,
      ),
      tile(t("chatadmin.queue"), `${overview.queue_running} / ${overview.queue_waiting}`),
      tile(t("chatadmin.busy"), overview.busy_rejections_since_restart),
      tile(t("chatadmin.turns"), overview.turns),
      tile(t("chatadmin.firstCards"), pair(overview.first_cards_seconds)),
      tile(t("chatadmin.done"), pair(overview.done_seconds)),
      tile(t("chatadmin.queued"), pair(overview.queue_wait_seconds)),
      tile(
        t("chatadmin.thumbs"),
        rate === null ? "–" : `${Math.round(rate * 100)}% (${overview.feedback.up}/${overview.feedback.up + overview.feedback.down})`,
      ),
    ]),
    el("h3", { class: "section__heading", text: t("chatadmin.perDay") }),
    overview.per_day.length
      ? el("div", { class: "table-scroll" }, el("table", { class: "sources" }, [
          el("thead", {}, [
            el("tr", {}, [
              el("th", { text: t("chatadmin.day") }),
              ...outcomes.map((outcome) => el("th", { text: outcome })),
            ]),
          ]),
          el(
            "tbody",
            {},
            [...overview.per_day].reverse().map((day) =>
              el("tr", {}, [
                el("td", { text: day.day }),
                ...outcomes.map((outcome) => el("td", { text: String(day.outcomes[outcome] ?? 0) })),
              ]),
            ),
          ),
        ]))
      : el("p", { class: "state__body", text: t("chatadmin.none") }),
  ]);
  return null;
}

/* Films members added by hand, newest first.
 *
 * Only those no service lists yet: one a sync has found is catalog data and
 * leaves this list by itself. Removing one takes every member's rating of it
 * along, so the button asks twice. */
async function additionsPanel(panel, { t, app }) {
  const problem = el("p", { class: "form__problem", role: "alert" });
  const list = el("div", { class: "members" });

  async function refresh() {
    problem.textContent = "";
    let page;
    try {
      page = await listAdditions();
    } catch (error) {
      problem.textContent = error?.detail || t("error.body");
      return;
    }
    replace(
      list,
      page.items.length
        ? page.items.map((row) => additionRow(row, { t, app, refresh, problem }))
        : el("p", { class: "state__body", text: t("additions.none") }),
    );
  }

  replace(panel, [
    el("h2", { class: "section__heading", text: t("additions.title") }),
    el("p", { class: "state__body", text: t("additions.explain") }),
    problem,
    list,
  ]);
  await refresh();
  return null;
}

function additionRow(row, { t, app, refresh, problem }) {
  const { language } = app.get();
  let armed = false;
  const remove = el("button", {
    class: "button button--quiet",
    type: "button",
    text: t("additions.remove"),
    onClick: async () => {
      if (!armed) {
        armed = true;
        remove.textContent = t("additions.removeConfirm", { count: row.members });
        remove.classList.add("button--danger");
        return;
      }
      remove.disabled = true;
      problem.textContent = "";
      try {
        await removeAddition(row.title.id);
        app.set({ userAddedCount: Math.max(0, (app.get().userAddedCount ?? 1) - 1) });
        await refresh();
      } catch (error) {
        problem.textContent = error?.detail || t("error.body");
        remove.disabled = false;
      }
    },
  });

  const name = displayName(row.title, language);
  return el("div", { class: "members__row" }, [
    el("a", {
      class: "members__email additions__name",
      href: `#/title/${row.title.id}`,
      text: row.title.year ? `${name} (${row.title.year})` : name,
    }),
    el("span", {
      class: "members__note",
      text: t("additions.by", {
        name: row.added_by ?? t("additions.formerMember"),
        date: formatDate(row.added_at, language),
        count: row.members,
      }),
    }),
    el("span", { class: "members__actions" }, [remove]),
  ]);
}
