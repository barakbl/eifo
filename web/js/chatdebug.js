/* The chat debug panel: a closed "Debug" disclosure under an answer with the
 * turn's timeline (model steps, tool calls, how it ended). Only administrators
 * with the `eifo-193-chat-debug` toggle on ever get a trace; everyone else's
 * messages are rendered without this.
 *
 * The panel is for us, not for members: always English and left to right,
 * whatever the site language, so its text lives here, not in i18n.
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

/** Every visible word of the panel. */
const TEXT = {
  title: "Debug",
  none: "No trace was stored for this turn.",
  running: "The turn is still running…",
  copy: "Copy trace as JSON",
  copied: "Copied",
  copyFailed: "Couldn't copy",
  noCall: "no tool call",
  toolError: "error",
  noResult: "no results",
  args: "Arguments",
  result: "Raw result",
};

/** One sentence per kind of row, shown under it (visible on mobile too). */
const HINTS = {
  turn: "The profile, model and host that ran this turn, the language, how long it waited for a model slot, turns left today, the size and fingerprint of the cached prompt start, and the time limit.",
  step: "One call to the model: time taken, prompt tokens that were new / reused from cache, tokens written, and what it decided (a tool call or text).",
  tool: "A tool the server ran for the model, how long it took, and what it returned (cards, counts). Open for the exact arguments and raw result.",
  outcome: "How the turn ended and why.",
  args: "The arguments the model passed to the tool.",
  result: "The tool's raw result, exactly as the model received it.",
  noCall: "The model answered without calling a tool, so this step ends the turn.",
  toolError: "The tool failed; open it for the arguments and the error text.",
  running: "No outcome yet: the model or a tool is still working.",
  none: "Only turns answered while debug was on keep a trace.",
};

function hint(kind) {
  return el("small", { class: "chat-debug__hint", text: HINTS[kind] });
}

/** A line with its description under it. */
function row(kind, line) {
  return el("div", { class: "chat-debug__row" }, [line, hint(kind)]);
}

/** `Model step 1 · 1.9 s · 145 in / 5,764 cached / 29 out → find {...}` */
export function stepLine(step) {
  const reply = step?.reply ?? {};
  const calls = Array.isArray(reply.calls) ? reply.calls : [];
  let result;
  if (calls.length) {
    result = calls.map((call) => `${call.name} ${JSON.stringify(call.args ?? {})}`).join("; ");
  } else if (reply.text) {
    result = `${TEXT.noCall}, text: "${clip(reply.text, TEXT_PREVIEW)}"`;
  } else {
    result = TEXT.noCall;
  }
  const tokens = step?.tokens ?? {};
  return (
    `Model step ${step?.n ?? "?"} · ${seconds(step?.ms)} · ${number(tokens.input)} in / ` +
    `${number(tokens.cached)} cached / ${number(tokens.output)} out → ${result}`
  );
}

/** `people 0, titles 1: name (id)` */
export function toolSummary(tool) {
  if (tool?.is_error) return TEXT.toolError;
  const parts = [];
  const counts = Object.entries(tool?.counts ?? {});
  if (counts.length) parts.push(counts.map(([key, count]) => `${key} ${count}`).join(", "));
  if (Number(tool?.cards) > 0) {
    parts.push(`${tool.cards} cards (${(tool.card_ids ?? []).join(", ")})`);
  }
  const named = Array.isArray(tool?.titles) ? tool.titles : [];
  const body = parts.join(" · ") || TEXT.noResult;
  return named.length ? `${body}: ${named.join(", ")}` : body;
}

/** `find · 120 ms → people 0, titles 1: name (id)` */
export function toolLine(tool) {
  return `${tool?.name ?? "?"} · ${number(tool?.ms)} ms → ${toolSummary(tool)}`;
}

export function outcomeLine(end) {
  if (!end) return TEXT.running;
  return `Outcome: ${end.outcome || "-"}: ${end.why || "-"}`;
}

function turnLine(turn) {
  const host = turn.host ? `@${turn.host}` : "";
  const bits = [
    `${turn.profile ?? ""} ${turn.model ?? ""}${host}`.trim(),
    turn.lang,
    `queue wait ${number(turn.ms_queued)} ms`,
    turn.quota_left === null || turn.quota_left === undefined
      ? null
      : `${number(turn.quota_left)} turns left`,
    turn.cached_warm === null || turn.cached_warm === undefined
      ? null
      : turn.cached_warm
        ? "prefix warm"
        : "prefix cold",
    turn.prefix_chars === undefined
      ? null
      : `prompt ~${number(turn.prefix_tokens_est)} tokens #${turn.prefix_hash}`,
    `deadline ${turn.deadline_s} s`,
  ];
  return bits.filter(Boolean).join(" · ");
}

function pre(text) {
  return el("pre", { class: "chat-debug__pre", dir: "ltr", text });
}

function pretty(value) {
  return JSON.stringify(value ?? {}, null, 2);
}

function label(kind) {
  return el("p", { class: "chat-debug__label" }, [
    el("span", { text: TEXT[kind] }),
    hint(kind),
  ]);
}

function toolNode(tool) {
  // The description sits inside the summary so it shows while the tool is closed.
  const summary = el("summary", { class: "chat-debug__toolsummary" }, [
    el("span", { class: "chat-debug__line", text: toolLine(tool) }),
    hint(tool?.is_error ? "toolError" : "tool"),
  ]);
  return el("details", { class: "chat-debug__tool" }, [
    summary,
    label("args"),
    pre(pretty(tool.args)),
    label("result"),
    pre(String(tool.result ?? "")),
  ]);
}

function stepNode(step) {
  const reply = step?.reply ?? {};
  const noCall = !(Array.isArray(reply.calls) && reply.calls.length);
  const line = el("p", { class: "chat-debug__line chat-debug__step", text: stepLine(step) });
  const kids = [line, hint("step")];
  if (noCall) kids.push(hint("noCall"));
  return el("div", { class: "chat-debug__row" }, kids);
}

function timeline(trace) {
  const steps = Array.isArray(trace.steps) ? trace.steps : [];
  const tools = Array.isArray(trace.tools) ? trace.tools : [];
  const known = new Set(steps.map((step) => step.n));
  const rows = [];
  if (trace.turn) {
    rows.push(row("turn", el("p", { class: "chat-debug__turn", text: turnLine(trace.turn) })));
  }
  // Tools of a turn with no model step (the instant paths) come first.
  for (const tool of tools) if (!known.has(tool.step)) rows.push(toolNode(tool));
  for (const step of steps) {
    rows.push(stepNode(step));
    for (const tool of tools) if (tool.step === step.n) rows.push(toolNode(tool));
  }
  const ended = Boolean(trace.end);
  rows.push(
    row(
      ended ? "outcome" : "running",
      el("p", { class: "chat-debug__line chat-debug__outcome", text: outcomeLine(trace.end) }),
    ),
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
 * Always English and left to right; a `t` option is accepted and ignored.
 */
export function renderDebug(
  trace,
  { enabled = false, open = false, onToggle = null, writeText = defaultWrite } = {},
) {
  if (!enabled && !trace) return null;
  const node = el("details", { class: "chat-debug", dir: "ltr", lang: "en" }, [
    el("summary", { class: "chat-debug__summary", text: TEXT.title }),
  ]);
  node.open = Boolean(open);
  if (typeof onToggle === "function") {
    node.addEventListener("toggle", () => onToggle(Boolean(node.open)));
  }
  if (!trace) {
    node.append(
      el("div", { class: "chat-debug__none" }, [
        el("p", { text: TEXT.none }),
        hint("none"),
      ]),
    );
    return node;
  }

  const status = el("span", { class: "chat-debug__copied", role: "status" });
  const copy = el("button", {
    class: "button button--quiet chat-debug__copy",
    type: "button",
    text: TEXT.copy,
    onClick: async () => {
      try {
        await writeText(JSON.stringify(trace, null, 2));
        status.textContent = TEXT.copied;
      } catch {
        status.textContent = TEXT.copyFailed;
      }
    },
  });
  node.append(
    el("div", { class: "chat-debug__body" }, timeline(trace)),
    el("p", { class: "chat-debug__actions" }, [copy, status]),
  );
  return node;
}
