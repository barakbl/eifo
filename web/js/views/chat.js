/* `#/chat` - ask for something to watch, in words.
 *
 * Slow mode: a turn takes 10-30 seconds, so the page says at every moment what
 * is happening (queue place, the model's current search, elapsed time) and lets
 * the member stop it. Behind the `eifo-193-chat` toggle.
 */

import {
  ApiError,
  deleteAllChatConversations,
  deleteChatConversation,
  getChatConfig,
  getChatConversation,
  listChatConversations,
  markChatNoticeSeen,
  postChatFeedback,
  postChatMore,
} from "../api.js";
import { loadMineFor, cardActions } from "../account.js";
import { conversationLabel, isTurnLimit, noticeVisible, turnToItems } from "../chathistory.js";
import { mergeDebug } from "../chatdebug.js";
import { renderMessage, renderUserMessage } from "../chatrender.js";
import { streamRecipe, streamRefine, streamTurn } from "../chatstream.js";
import { hasFeature } from "../features.js";
import { el, replace, stateBlock } from "../ui.js";

export const CHAT_FEATURE = "eifo-193-chat";
/** Seconds before the "still working" hint appears. */
export const ELAPSED_HINT_SECONDS = 5;

/**
 * Which state an error belongs to. Codes and statuses for busy and quota are
 * owned by the slow-mode ticket, so this matches leniently.
 */
export function classifyError({ code = "", status = 0 } = {}) {
  if (isTurnLimit({ code, status })) return "turnLimit";
  const c = String(code).toLowerCase();
  if (status === 429 || c.includes("quota") || c.includes("limit")) return "quota";
  if (c.includes("busy") || c.includes("queue_full")) return "busy";
  if (c.includes("timeout")) return "timeout";
  if (status === 503 || c.includes("unavailable")) return "unavailable";
  return "error";
}

/** Grow a textarea to its text; the CSS max-block-size caps it. */
export function fitTextarea(box) {
  box.style.height = "auto";
  if (!box.scrollHeight) return;
  // scrollHeight leaves out the border, which border-box sizing counts.
  let border = 0;
  if (typeof getComputedStyle === "function") {
    const cs = getComputedStyle(box);
    border = (parseFloat(cs.borderTopWidth) || 0) + (parseFloat(cs.borderBottomWidth) || 0);
  }
  box.style.height = `${box.scrollHeight + border}px`;
}

/** The config's state before any message: unavailable, quota or ready. */
export function configState(config) {
  if (!config || config.available === false) return "unavailable";
  if (config.turns_left === 0) return "quota";
  return "ready";
}

function formatReset(value, language) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(language, { hour: "2-digit", minute: "2-digit", weekday: "short" });
}

export function createChatView({ mount, app, router, items: mine }) {
  return async function render() {
    const { t, language, user } = app.get();

    if (!user || !hasFeature(CHAT_FEATURE)) {
      replace(
        mount,
        el(
          "div",
          { class: "shell" },
          stateBlock({
            title: t("chat.featureOff"),
            actionLabel: t("mylist.browse"),
            onAction: () => router.navigate("home"),
          }),
        ),
      );
      return null;
    }

    let controller = null;
    // The instant paths (starters, refine chips) run beside a model turn; Stop
    // ends only the model turn, leaving these to finish.
    const instantRuns = new Set();
    let timer = null;
    let conversationId = null;
    let running = false;
    let startedAt = 0;
    let tornDown = false;
    let refreshHistoryAfterTurn = false;
    // Set from the config: an administrator with the debug toggle on.
    let debugOn = false;

    const thread = el("div", { class: "chat__thread" });
    const banner = el("div", { class: "chat__banner" });
    const queueLine = el("p", {
      class: "chat__queue",
      role: "status",
      "aria-live": "polite",
      hidden: true,
    });
    const statusLine = el("p", {
      class: "chat__status",
      role: "status",
      "aria-live": "polite",
    });
    const hint = el("p", {
      class: "chat__hint",
      role: "status",
      "aria-live": "polite",
      hidden: true,
    });
    const starters = el("div", {
      class: "chat__starters",
      role: "group",
      "aria-label": t("chat.startersLabel"),
      dataset: { slot: "starters" },
    });
    const empty = el("div", { class: "state chat__empty" }, [
      el("p", { class: "state__title", text: t("chat.empty") }),
      starters,
    ]);
    const input = el("textarea", {
      class: "chat__input",
      rows: "1",
      maxlength: "2000",
      placeholder: t("chat.placeholder"),
      "aria-label": t("chat.placeholder"),
    });
    const fitInput = () => fitTextarea(input);
    input.addEventListener("input", fitInput);
    const sendButton = el("button", {
      class: "button chat__send",
      type: "submit",
      text: t("chat.send"),
    });
    const stopButton = el("button", {
      class: "button chat__stop",
      type: "button",
      text: t("chat.stop"),
      hidden: true,
      onClick: () => stop(),
    });
    const composer = el("form", { class: "chat__composer" }, [input, sendButton, stopButton]);

    const noticeSlot = el("div", { class: "chat__noticeslot" });
    const historyList = el("ul", { class: "chat__historylist" });
    const historyConfirm = el("div", { class: "chat__confirmslot" });
    const newButton = el("button", {
      class: "button chat__new",
      type: "button",
      text: t("chat.newConversation"),
      onClick: () => newConversation(),
    });
    const deleteAllButton = el("button", {
      class: "button button--quiet chat__deleteall",
      type: "button",
      text: t("chat.deleteAll"),
      onClick: () => askConfirm(t("chat.confirmDeleteAll"), deleteAll),
    });
    const closeHistory = el("button", {
      class: "button button--quiet chat__historyclose",
      type: "button",
      text: t("chat.historyClose"),
      onClick: () => toggleHistory(false),
    });
    const sidebar = el(
      "aside",
      { class: "chat__history", id: "chat-history", "aria-label": t("chat.history") },
      [
        el("div", { class: "chat__historyhead" }, [
          el("h2", { class: "chat__historytitle", text: t("chat.history") }),
          closeHistory,
        ]),
        historyList,
        historyConfirm,
        deleteAllButton,
      ],
    );
    const historyToggle = el("button", {
      class: "button button--quiet chat__historytoggle",
      type: "button",
      text: t("chat.historyOpen"),
      "aria-controls": "chat-history",
      "aria-expanded": "false",
      onClick: () => toggleHistory(),
    });

    const scrim = el("div", {
      class: "chat__scrim",
      "aria-hidden": "true",
      onClick: () => toggleHistory(false),
    });

    const main = el("div", { class: "chat__main" }, [
      noticeSlot,
      banner,
      el("div", { class: "chat__scroll" }, [empty, thread]),
      el("div", { class: "chat__dock" }, [
        el("div", { class: "chat__live" }, [queueLine, statusLine, hint]),
        composer,
      ]),
    ]);
    // The shared page head, as on For you: a title, a line about the page, a
    // divider; the page's actions sit on the end side.
    const head = el("div", { class: "foryou__head chat__head shell" }, [
      el("div", { class: "chat__headtext" }, [
        el("h1", { class: "page__title", text: t("chat.title") }),
        el("p", { class: "foryou__note", text: t("chat.lede") }),
      ]),
      el("div", { class: "chat__actions" }, [historyToggle, newButton]),
    ]);
    const page = el("section", { class: "chat" }, [
      head,
      el("div", { class: "chat__body shell" }, [sidebar, scrim, main]),
    ]);
    replace(mount, page);

    const mobileSheet = () => globalThis.matchMedia?.("(max-width: 48rem)")?.matches === true;
    const onKeydown = (event) => {
      if (event.key === "Escape" && page.classList.contains("chat--historyopen")) {
        toggleHistory(false);
      }
    };
    document.addEventListener("keydown", onKeydown);

    function toggleHistory(force) {
      const wasOpen = page.classList.contains("chat--historyopen");
      const open = force ?? !wasOpen;
      page.classList.toggle("chat--historyopen", open);
      historyToggle.setAttribute("aria-expanded", String(open));
      // On a phone the sheet is modal: the thread behind it must not be reachable.
      const modal = open && mobileSheet();
      main.inert = modal;
      if (modal && !wasOpen) closeHistory.focus();
      else if (!open && wasOpen && mobileSheet()) historyToggle.focus();
    }

    /** An in-page "are you sure", never `confirm()`. */
    function askConfirm(question, onYes, slot = historyConfirm, trigger = deleteAllButton) {
      const dismiss = (refocus = true) => {
        replace(historyConfirm, null);
        for (const node of historyList.querySelectorAll(".chat__confirmslot")) replace(node, null);
        if (refocus) trigger.focus();
      };
      dismiss(false);
      const no = el("button", {
        class: "button button--quiet chat__confirmno",
        type: "button",
        text: t("chat.confirmNo"),
        onClick: () => dismiss(),
      });
      replace(
        slot,
        el("div", { class: "chat__confirm", role: "alertdialog", "aria-label": question }, [
          el("p", { text: question }),
          el("button", {
            class: "button chat__confirmyes",
            type: "button",
            text: t("chat.confirmYes"),
            onClick: async () => {
              dismiss(false);
              await onYes();
            },
          }),
          no,
        ]),
      );
      no.focus();
      slot.scrollIntoView?.({ block: "nearest" });
    }

    function newConversation() {
      if (running) return;
      conversationId = null;
      replace(thread);
      empty.hidden = false;
      showBanner("", "");
      input.disabled = false;
      sendButton.disabled = false;
      toggleHistory(false);
      input.focus();
    }

    async function refreshHistory() {
      let rows = [];
      try {
        rows = await listChatConversations();
      } catch (error) {
        if (error?.name === "AbortError" || tornDown) return;
        // A failed load is not an empty history: say so, and keep deletion reachable.
        deleteAllButton.hidden = false;
        replace(
          historyList,
          el("li", { class: "chat__historyerror", role: "alert" }, [
            el("span", { text: t("chat.historyFailed") }),
            el("button", {
              class: "button button--quiet chat__historyretry",
              type: "button",
              text: t("chat.retry"),
              onClick: () => refreshHistory(),
            }),
          ]),
        );
        return;
      }
      if (tornDown) return;
      deleteAllButton.hidden = rows.length === 0;
      if (!rows.length) {
        replace(historyList, el("li", { class: "chat__historyempty", text: t("chat.historyEmpty") }));
        return;
      }
      replace(
        historyList,
        rows.map((row) => {
          const label = conversationLabel(row, t("chat.untitled"));
          const slot = el("div", { class: "chat__confirmslot" });
          const del = el("button", {
            class: "chat__historydelete",
            type: "button",
            text: t("chat.delete"),
            "aria-label": t("chat.deleteNamed", { title: label }),
            onClick: () =>
              askConfirm(t("chat.confirmDeleteNamed", { title: label }), () => deleteOne(row.id), slot, del),
          });
          return el(
            "li",
            {
              class: "chat__historyitem",
              dataset: { id: String(row.id) },
            },
            [
              el("button", {
                class: "chat__historyopen",
                type: "button",
                text: label,
                title: label,
                "aria-current": row.id === conversationId ? "true" : null,
                onClick: () => openConversation(row.id),
              }),
              del,
              slot,
            ],
          );
        }),
      );
    }

    /** The eye and bookmark on a card, as on every other grid. */
    const actionsFor = (titleId) => cardActions({ titleId, items: mine, t });

    /** Light up the toggles of titles the member already keeps, then repaint. */
    async function loadHeld(ids, repaint) {
      if (!mine || !ids.length) return;
      if ((await loadMineFor(ids, { user, items: mine })) && !tornDown) repaint();
    }

    async function openConversation(id) {
      if (running) return;
      let detail;
      try {
        detail = await getChatConversation(id);
      } catch (error) {
        if (error?.name === "AbortError" || tornDown) return;
        showBanner("error", t("chat.error"));
        return;
      }
      if (tornDown) return;
      await loadHeld(
        (detail.turns ?? []).flatMap((turn) => turnToItems(turn).flatMap(cardIds)),
        () => {},
      );
      if (tornDown) return;
      conversationId = detail.id;
      replace(thread);
      empty.hidden = true;
      showBanner("", "");
      for (const turn of detail.turns ?? []) {
        thread.append(renderUserMessage(turn.message));
        const items = turnToItems(turn);
        if (items.length) {
          thread.append(
            renderMessage(items, {
              language,
              t,
              withFeedback: false,
              actionsFor,
              debug: detail.debug_enabled ? { trace: turn.debug ?? null, enabled: true } : null,
            }),
          );
        } else if (detail.debug_enabled) {
          thread.append(renderMessage([], { language, t, debug: { trace: turn.debug ?? null, enabled: true } }));
        }
      }
      if (detail.locked) lockOut("turnLimit");
      else {
        input.disabled = false;
        sendButton.disabled = false;
      }
      toggleHistory(false);
    }

    async function deleteOne(id) {
      try {
        await deleteChatConversation(id);
      } catch (error) {
        if (!tornDown) showBanner("error", t("chat.error"));
        return;
      }
      if (id === conversationId) newConversation();
      await refreshHistory();
    }

    async function deleteAll() {
      try {
        await deleteAllChatConversations();
      } catch (error) {
        if (!tornDown) showBanner("error", t("chat.error"));
        return;
      }
      newConversation();
      await refreshHistory();
    }

    function showNotice(notice) {
      const dismiss = el("button", {
        class: "button chat__noticeok",
        type: "button",
        text: t("chat.noticeOk"),
        onClick: async () => {
          // Hide at once; if recording fails the notice simply shows again next time.
          replace(noticeSlot, null);
          try {
            await markChatNoticeSeen();
          } catch {
            // Not seen on the server: it will be offered again on the next visit.
          }
        },
      });
      replace(
        noticeSlot,
        el("div", { class: "notice chat__firstuse", role: "region", "aria-label": t("chat.noticeTitle") }, [
          el("h2", { class: "chat__noticetitle", text: t("chat.noticeTitle") }),
          el("p", { text: notice.text }),
          dismiss,
        ]),
      );
    }

    function showBanner(kind, text, withNew = false) {
      // A stop is the member's own doing: announce it calmly, not as an alert.
      const role = kind === "stopped" || kind === "busy" ? "status" : "alert";
      replace(
        banner,
        text
          ? el("div", { class: `notice chat__notice chat__notice--${kind}`, role }, [
              el("p", { text }),
              withNew
                ? el("button", {
                    class: "button chat__newfromlimit",
                    type: "button",
                    text: t("chat.newConversation"),
                    onClick: () => newConversation(),
                  })
                : null,
            ])
          : null,
      );
    }

    function setRunning(value) {
      running = value;
      sendButton.disabled = value;
      input.disabled = value;
      stopButton.hidden = !value;
      page.classList.toggle("chat--running", value);
      if (!value) {
        clearInterval(timer);
        timer = null;
        queueLine.hidden = true;
        hint.hidden = true;
        statusLine.textContent = "";
      }
    }

    function describe(kind, extra = {}) {
      if (kind === "quota") {
        const when = formatReset(extra.resetAt, language);
        return when ? t("chat.quotaAt", { time: when }) : t("chat.quota");
      }
      return t(`chat.${kind}`);
    }

    let locked = false;

    function lockOut(kind, extra) {
      showBanner(kind, describe(kind, extra));
      if (kind === "turnLimit") {
        input.disabled = true;
        sendButton.disabled = true;
        showBanner(kind, describe(kind), true);
      } else if (kind === "unavailable" || kind === "quota") {
        locked = true;
        input.disabled = true;
        sendButton.disabled = true;
      }
    }

    function handle(event, data, turn) {
      switch (event) {
        case "turn":
          if (Number.isInteger(data?.conversation_id)) conversationId = data.conversation_id;
          refreshHistoryAfterTurn = true;
          break;
        case "queue":
          if (!turn.instant && Number.isInteger(data?.position) && data.position > 0) {
            queueLine.textContent = t("chat.queue", { position: data.position });
            queueLine.hidden = false;
          }
          break;
        case "status":
          // An instant run leaves the model turn's queue and status lines alone.
          if (!turn.instant) {
            queueLine.hidden = true;
            statusLine.textContent = String(data?.label ?? "");
          }
          turn.pills.set(data?.call_id, data?.pills);
          break;
        case "results":
          turn.items.push({ type: "results", ...data, pills: data?.pills ?? turn.pills.get(data?.call_id) });
          paint(turn);
          loadHeld(cardIds(turn.items.at(-1)), () => paint(turn));
          break;
        case "text":
          turn.items.push({ type: "text", ...data });
          paint(turn);
          break;
        case "debug":
          // Only ever sent to an administrator with the toggle on.
          debugOn = true;
          turn.debug = mergeDebug(turn.debug, data);
          paint(turn);
          break;
        case "done":
          turn.done = true;
          if (Number.isInteger(data?.turn_id)) turn.turnId = data.turn_id;
          if (turn.node && turn.turnId !== undefined) paint(turn);
          break;
        case "error":
          turn.failure = { code: data?.code ?? "", resetAt: data?.reset_at };
          break;
        default:
          break;
      }
    }

    function cardIds(item) {
      return item?.type === "results" ? (item.cards ?? []).map((card) => card.id) : [];
    }

    function paint(turn) {
      const turnId = turn.turnId;
      const node = renderMessage(turn.items, {
        language,
        t,
        actionsFor,
        withFeedback: turn.done && turnId !== undefined && !turn.failure,
        onRefine: refine,
        onMore: loadMore,
        onVote: (value) => postChatFeedback(turnId, value),
        debug:
          debugOn || turn.debug
            ? {
                trace: turn.debug ?? null,
                enabled: true,
                open: Boolean(turn.debugOpen),
                onToggle: (open) => {
                  turn.debugOpen = open;
                },
              }
            : null,
      });
      if (turn.node) turn.node.replaceWith(node);
      else thread.append(node);
      turn.node = node;
      reveal(node);
    }

    /** Keep the newest content in view above the sticky composer. */
    function reveal(node) {
      if (typeof node?.scrollIntoView !== "function") return;
      const calm =
        typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
      node.scrollIntoView({ block: "nearest", behavior: calm ? "auto" : "smooth" });
    }

    async function send() {
      const message = input.value.trim();
      if (!message || running) return;
      input.value = "";
      fitInput();
      empty.hidden = true;
      showBanner("", "");
      const sent = renderUserMessage(message);
      thread.append(sent);
      reveal(sent);
      setRunning(true);

      controller = new AbortController();
      startedAt = Date.now();
      timer = setInterval(() => {
        const seconds = Math.floor((Date.now() - startedAt) / 1000);
        if (seconds >= ELAPSED_HINT_SECONDS) {
          hint.textContent = t("chat.elapsed", { seconds });
          hint.hidden = false;
        }
      }, 1000);

      const turn = { items: [], pills: new Map(), node: null, failure: null, done: false };
      let stopped = false;
      let threw = false;
      try {
        for await (const { event, data } of streamTurn({
          message,
          conversationId,
          lang: language,
          signal: controller.signal,
        })) {
          handle(event, data, turn);
        }
        stopped = controller.signal.aborted;
      } catch (error) {
        if (tornDown) return;
        threw = true;
        const kind =
          error instanceof ApiError
            ? classifyError({ status: error.status })
            : "error";
        const resetAt = error instanceof ApiError ? error.detail : undefined;
        lockOut(kind, { resetAt });
      }
      if (tornDown) return;
      let failed = false;
      if (turn.failure) {
        failed = true;
        lockOut(classifyError({ code: turn.failure.code }), { resetAt: turn.failure.resetAt });
      } else if (stopped) {
        failed = true;
        showBanner("stopped", t("chat.stopped"));
      } else if (threw) {
        failed = true;
      } else if (!turn.done) {
        // The stream ended without `done` or `error`: the connection was cut.
        failed = true;
        lockOut("error");
      }
      controller = null;
      if (refreshHistoryAfterTurn) {
        refreshHistoryAfterTurn = false;
        refreshHistory();
      }
      const keepLocked = banner.querySelector(".chat__notice--quota, .chat__notice--unavailable, .chat__notice--turnLimit");
      setRunning(false);
      // Give the member their words back so a retry is one keypress.
      if (failed && !input.value) input.value = message;
      if (keepLocked) {
        input.disabled = true;
        sendButton.disabled = true;
      } else {
        input.focus();
      }
    }

    /**
     * Run a starter or a refine chip: no model, so no queue, timer or Stop, and
     * it never waits for a model turn that is queued or running.
     */
    async function runInstant(label, open, trigger = null) {
      const hadFocusedStarter = !empty.hidden;
      empty.hidden = true;
      // A quota or unavailable lock explains why typing is off: keep it.
      if (!locked) showBanner("", "");
      // The starter the keyboard was on just disappeared: hand focus to the composer.
      if (hadFocusedStarter && !input.disabled) input.focus();
      const sent = renderUserMessage(label);
      thread.append(sent);
      reveal(sent);
      if (trigger) trigger.disabled = true;

      const own = new AbortController();
      instantRuns.add(own);
      const turn = { items: [], pills: new Map(), node: null, failure: null, done: false };
      turn.instant = true;
      let threw = false;
      try {
        for await (const { event, data } of open(own.signal)) handle(event, data, turn);
      } catch {
        threw = true;
      } finally {
        instantRuns.delete(own);
      }
      if (tornDown) return;
      if (trigger) trigger.disabled = false;
      // An instant path costs no quota: a failure here is only an error notice.
      if (!locked && (threw || turn.failure || !turn.done)) showBanner("error", t("chat.error"));
    }

    function startRecipe(starter, trigger) {
      return runInstant(
        starter.label,
        (signal) =>
          streamRecipe({ key: starter.key, conversationId, lang: language, signal }),
        trigger,
      );
    }

    function refine(results, chip, trigger) {
      if (!Number.isInteger(conversationId)) return null;
      return runInstant(
        chip.label,
        (signal) =>
          streamRefine({
            conversationId,
            tool: results.tool,
            args: chip.args ?? {},
            label: chip.label,
            lang: language,
            signal,
          }),
        trigger,
      );
    }

    /**
     * The next page of a result's listing, without the model. The cards join the
     * result, so a repaint keeps them.
     */
    async function loadMore(results, page) {
      if (!Number.isInteger(conversationId)) throw new Error("no conversation");
      const got = await postChatMore({
        conversationId,
        tool: results.tool,
        args: results.args ?? {},
        page,
      });
      const cards = Array.isArray(got?.cards) ? got.cards : [];
      await loadHeld(
        cards.map((card) => card.id),
        () => {},
      );
      const known = new Set((results.cards ?? []).map((card) => card.id));
      results.cards = [...(results.cards ?? []), ...cards.filter((card) => !known.has(card.id))];
      results.page = page;
      if (Number.isInteger(got?.total)) results.total = got.total;
      return got;
    }

    function showStarters(list) {
      const items = (Array.isArray(list) ? list : []).filter(
        (item) => item && typeof item.key === "string" && typeof item.label === "string",
      );
      replace(
        starters,
        items.map((item) =>
          el("button", {
            type: "button",
            class: "chip",
            text: item.label,
            onClick: (event) => startRecipe(item, event?.currentTarget ?? null),
          }),
        ),
      );
    }

    function stop() {
      controller?.abort();
    }

    composer.addEventListener("submit", (event) => {
      event.preventDefault();
      send();
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        send();
      }
    });
    const onEscape = (event) => {
      if (event.key === "Escape" && running) stop();
    };
    document.addEventListener("keydown", onEscape);

    // The config decides the first state; a failure to read it is an error,
    // not "unavailable" - the member can still try a message.
    refreshHistory();
    try {
      const config = await getChatConfig({ lang: language });
      debugOn = config?.debug === true;
      if (noticeVisible(config)) showNotice(config.notice);
      const state = configState(config);
      showStarters(config?.starters);
      if (state !== "ready") lockOut(state, { resetAt: config?.resets_at ?? config?.reset_at });
    } catch (error) {
      showBanner("error", t("chat.error"));
      if (error?.name === "AbortError") return null;
    }

    return () => {
      tornDown = true;
      controller?.abort();
      for (const own of instantRuns) own.abort();
      clearInterval(timer);
      document.removeEventListener("keydown", onEscape);
      document.removeEventListener("keydown", onKeydown);
    };
  };
}
