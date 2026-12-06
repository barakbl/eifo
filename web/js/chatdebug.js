/* The chat debug panel: a closed "Debug" disclosure under an answer with the
 * turn's timeline (model steps, tool calls, how it ended). Only administrators
 * with the `eifo-193-chat-debug` toggle on ever get a trace; everyone else's
 * messages are rendered without this.
 *
 * Pure functions from the trace to DOM nodes. Everything reaches the page as
 * text (`el({text})`), never as markup: arguments and results are model and
 * catalog text.
 */

import { el } from "./ui.js";

/** Longest model text shown on a step line. */
const TEXT_PREVIEW = 120;

/**
 * Fold one `debug` event into the trace collected so far. The shape is the
 * stored one: `{turn, steps, tools, end}`.
 */
export function mergeDebug(trace, data) {
  const next = trace ?? { turn: null, steps: [], tools: [], end: null };
  const { kind, ...payload } = data ?? {};
  if (kind === "turn") next.turn = payload;
  else if (kind === "step") next.steps.push(payload);
  else if (kind === "tool") next.tools.push(payload);
  else if (kind === "end") next.end = payload;
  return next;
}

function clip(text, limit) {
  const value = String(text ?? "").replace(/\s+/g, " ").trim();
  return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
}

function seconds(ms) {
  return `${((Number(ms) || 0) / 1000).toFixed(1)} s`;
}

function number(value) {
  return (Number(value) || 0).toLocaleString("en");
}

/** `Model step 1 · 1.9 s · 145 in / 5,764 cached / 29 out → find {...}` */
export function stepLine(step, t) {
  const reply = step?.reply ?? {};
  const calls = Array.isArray(reply.calls) ? reply.calls : [];
  let result;
  if (calls.length) {
    result = calls.map((call) => `${call.name} ${JSON.stringify(call.args ?? {})}`).join("; ");
  } else if (reply.text) {
    result = t("chat.debug.noCallText", { text: clip(reply.text, TEXT_PREVIEW) });
  } else {
    result = t("chat.debug.noCall");
  }
  const tokens = step?.tokens ?? {};
  return t("chat.debug.step", {
    n: step?.n ?? "?",
    time: seconds(step?.ms),
    input: number(tokens.input),
    cached: number(tokens.cached),
    output: number(tokens.output),
    result,
  });
}

/** `find · 120 ms → people 0, titles 1: name (id)` */
export function toolSummary(tool, t) {
  if (tool?.is_error) return t("chat.debug.toolError");
  const parts = [];
  const counts = Object.entries(tool?.counts ?? {});
  if (counts.length) parts.push(counts.map(([key, count]) => `${key} ${count}`).join(", "));
  if (Number(tool?.cards) > 0) {
    parts.push(t("chat.debug.cards", { count: tool.cards, ids: (tool.card_ids ?? []).join(", ") }));
  }
  const named = Array.isArray(tool?.titles) ? tool.titles : [];
  const body = parts.join(" · ") || t("chat.debug.noResult");
  return named.length ? `${body}: ${named.join(", ")}` : body;
}

export function toolLine(tool, t) {
  return t("chat.debug.tool", {
    name: tool?.name ?? "?",
    ms: number(tool?.ms),
    summary: toolSummary(tool, t),
  });
}

export function outcomeLine(end, t) {
  if (!end) return t("chat.debug.running");
  return t("chat.debug.outcome", { outcome: end.outcome || "-", why: end.why || "-" });
}

function turnLine(turn, t) {
  const host = turn.host ? `@${turn.host}` : "";
  const bits = [
    `${turn.profile ?? ""} ${turn.model ?? ""}${host}`.trim(),
    turn.lang,
    t("chat.debug.queued", { ms: number(turn.ms_queued) }),
    turn.quota_left === null || turn.quota_left === undefined
      ? null
      : t("chat.debug.quota", { count: turn.quota_left }),
    turn.cached_warm === null || turn.cached_warm === undefined
      ? null
      : t(turn.cached_warm ? "chat.debug.warm" : "chat.debug.cold"),
    turn.prefix_chars === undefined
      ? null
      : t("chat.debug.prefix", {
          tokens: number(turn.prefix_tokens_est),
          hash: turn.prefix_hash,
        }),
    t("chat.debug.deadline", { seconds: turn.deadline_s }),
  ];
  return bits.filter(Boolean).join(" · ");
}

function pre(text) {
  // Always left to right: JSON stays readable inside a right-to-left page.
  return el("pre", { class: "chat-debug__pre", dir: "ltr", text });
}

function pretty(value) {
  return JSON.stringify(value ?? {}, null, 2);
}

function toolNode(tool, t) {
  const node = el("details", { class: "chat-debug__tool" }, [
    el("summary", { class: "chat-debug__line", text: toolLine(tool, t) }),
    el("p", { class: "chat-debug__label", text: t("chat.debug.args") }),
    pre(pretty(tool.args)),
    el("p", { class: "chat-debug__label", text: t("chat.debug.result") }),
    pre(String(tool.result ?? "")),
  ]);
  return node;
}

function timeline(trace, t) {
  const steps = Array.isArray(trace.steps) ? trace.steps : [];
  const tools = Array.isArray(trace.tools) ? trace.tools : [];
  const known = new Set(steps.map((step) => step.n));
  const rows = [];
  if (trace.turn) rows.push(el("p", { class: "chat-debug__turn", dir: "ltr", text: turnLine(trace.turn, t) }));
  // Tools of a turn with no model step (the instant paths) come first.
  for (const tool of tools) if (!known.has(tool.step)) rows.push(toolNode(tool, t));
  for (const step of steps) {
    rows.push(el("p", { class: "chat-debug__line chat-debug__step", dir: "ltr", text: stepLine(step, t) }));
    for (const tool of tools) if (tool.step === step.n) rows.push(toolNode(tool, t));
  }
  rows.push(
    el("p", { class: "chat-debug__line chat-debug__outcome", dir: "ltr", text: outcomeLine(trace.end, t) }),
  );
  return rows;
}

function defaultWrite(text) {
  const clipboard = globalThis.navigator?.clipboard;
  if (!clipboard?.writeText) return Promise.reject(new Error("no clipboard"));
  return clipboard.writeText(text);
}

/**
 * The disclosure for one turn, or `null` when the debug mode is off.
 * `trace` null with `enabled` true says that no trace was stored for the turn.
 * `onToggle(open)` lets the caller keep it open across repaints.
 */
export function renderDebug(
  trace,
  { t, enabled = false, open = false, onToggle = null, writeText = defaultWrite },
) {
  if (!enabled && !trace) return null;
  const node = el("details", { class: "chat-debug" }, [
    el("summary", { class: "chat-debug__summary", text: t("chat.debug.title") }),
  ]);
  node.open = Boolean(open);
  if (typeof onToggle === "function") {
    node.addEventListener("toggle", () => onToggle(Boolean(node.open)));
  }
  if (!trace) {
    node.append(el("p", { class: "chat-debug__none", text: t("chat.debug.none") }));
    return node;
  }

  const status = el("span", { class: "chat-debug__copied", role: "status" });
  const copy = el("button", {
    class: "button button--quiet chat-debug__copy",
    type: "button",
    text: t("chat.debug.copy"),
    onClick: async () => {
      try {
        await writeText(JSON.stringify(trace, null, 2));
        status.textContent = t("chat.debug.copied");
      } catch {
        status.textContent = t("chat.debug.copyFailed");
      }
    },
  });
  node.append(
    el("div", { class: "chat-debug__body" }, timeline(trace, t)),
    el("p", { class: "chat-debug__actions" }, [copy, status]),
  );
  return node;
}
