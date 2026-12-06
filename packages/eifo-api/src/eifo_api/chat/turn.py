"""One chat turn: the loop that runs the model and the tools, as a stream of events.

``run_turn`` is an async generator of typed events; the router turns them into
server-sent events. Nothing here knows about HTTP, so the loop is tested
directly with a ``FakeChatModel``.

Slow mode (``capabilities.advice`` false, the free local model): the model only
turns the sentence into tool calls. The turn ends as soon as a listing tool has
returned, and the *server* writes the heading and the "why" line from the
call's arguments and from data (``wording``). Advice mode adds one more model
call that explains the picks.

Records: the turn and the usage day are written once, whatever way the turn
ends (done, cut off, toggled off, error, or the client going away).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

from sqlalchemy.orm import Session, sessionmaker

from eifo_api.chat import facts
from eifo_api.chat.bridge import ToolResult as BridgeToolResult
from eifo_api.chat.compact import compact_result
from eifo_api.chat.context import history_messages, user_message
from eifo_api.chat.cost import cost_micro_usd
from eifo_api.chat.debug import DebugEvent, DebugTrace
from eifo_api.chat.grounding import Link, cut, ground, plain
from eifo_api.chat.messages import (
    Message,
    TextDelta,
    ToolCall,
    ToolCallDone,
    Usage,
)
from eifo_api.chat.messages import ToolResult as ToolResultMessage
from eifo_api.chat.models.base import ChatModel, ModelRequest, ModelStream
from eifo_api.chat.models.errors import ChatModelError, ModelTimeout, ModelUnavailable
from eifo_api.chat.normalize import genre_from_query
from eifo_api.chat.profiles import Profile
from eifo_api.chat.prompt import MAX_CHAT_RESULTS
from eifo_api.chat.queue import QueueTimeout, Ticket
from eifo_api.chat.runtime import Toolbox
from eifo_api.chat.store import append_turn, lock_on_decline_streak, record_usage, replay
from eifo_api.chat.wording import (
    DECLINES,
    LISTING_TOOLS,
    NOTICES,
    PAGED_TOOLS,
    Lang,
    WhyFacts,
    catalog_href,
    decline_match,
    heading,
    is_greeting,
    not_found_notice,
    pills,
    refine_chips,
    status_label,
    why,
)
from eifo_api.metrics import chat as chat_metrics
from eifo_core.hebrew import fold_he
from eifo_core.models import ChatConversation

logger = logging.getLogger("eifo.api.chat")

#: Tool calls one turn may run, over all its steps.
MAX_TOOL_CALLS = 6
#: Steps made only of ``find`` calls that do not count toward ``max_steps``: a
#: name lookup (and one retry in English) should not eat the budget the search
#: itself needs. Bounded by this, by ``MAX_TOOL_CALLS`` and by the deadline.
MAX_LOOKUP_STEPS = 2
#: The longest clarifying question the model may ask in slow mode.
MAX_QUESTION_CHARS = 200

# --- events ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TurnStarted:
    name: ClassVar[str] = "turn"
    conversation_id: int
    profile: str
    lang: Lang

    def data(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "profile": self.profile,
            "lang": self.lang,
        }


@dataclass(frozen=True, slots=True)
class Status:
    name: ClassVar[str] = "status"
    call_id: str
    tool: str
    label: str
    pills: list[dict[str, str]]

    def data(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "label": self.label,
            "pills": self.pills,
        }


@dataclass(frozen=True, slots=True)
class Results:
    name: ClassVar[str] = "results"
    call_id: str
    tool: str
    cards: list[dict[str, Any]]
    total: int
    catalog_href: str | None
    refine: list[dict[str, Any]]
    #: The arguments the listing ran with, so "+N more" can ask for the next page.
    args: dict[str, Any] = field(default_factory=dict)
    #: Whether the next page can be loaded without the model (``POST /me/chat/more``).
    pageable: bool = False

    def data(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "cards": self.cards,
            "total": self.total,
            "catalog_href": self.catalog_href,
            "refine": self.refine,
            "args": self.args,
            "pageable": self.pageable,
        }


@dataclass(frozen=True, slots=True)
class Text:
    """Words for the member. ``kind``: heading, why, answer, question, decline, notice."""

    name: ClassVar[str] = "text"
    text: str
    kind: str
    links: list[Link] = field(default_factory=list)
    call_id: str | None = None

    def data(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "kind": self.kind,
            "links": [link.as_dict() for link in self.links],
            "call_id": self.call_id,
        }


@dataclass(frozen=True, slots=True)
class Queued:
    """The turn is waiting for the model; ``position`` is its 1-based place in line."""

    name: ClassVar[str] = "queue"
    position: int

    def data(self) -> dict[str, Any]:
        return {"position": self.position}


@dataclass(frozen=True, slots=True)
class Done:
    name: ClassVar[str] = "done"
    outcome: str
    turn_id: int | None
    ms: int

    def data(self) -> dict[str, Any]:
        return {"outcome": self.outcome, "turn_id": self.turn_id, "ms": self.ms}


@dataclass(frozen=True, slots=True)
class Failed:
    name: ClassVar[str] = "error"
    code: str
    message: str

    def data(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


Event = TurnStarted | Queued | Status | Results | Text | Done | Failed | DebugEvent

_ERROR_MESSAGES: dict[Lang, dict[str, str]] = {
    "en": {
        "unavailable": "The assistant is not available right now. The rest of Eifo is.",
        "model_error": "The assistant could not answer that. Please try again.",
        "internal": "Something went wrong. Please try again.",
        "busy": "Chat is busy right now. Please try again in a minute.",
        "timeout": "That took too long. Try a shorter or more specific request.",
    },
    "he": {
        "unavailable": "העוזר לא זמין כרגע. שאר איפה עובד כרגיל.",
        "model_error": "העוזר לא הצליח לענות. נסו שוב.",
        "internal": "משהו השתבש. נסו שוב.",
        "busy": "הצ'אט עמוס כרגע. נסו שוב בעוד דקה.",
        "timeout": "זה לקח יותר מדי זמן. נסו בקשה קצרה או ספציפית יותר.",
    },
}


# --- inputs ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TurnInput:
    """What the member sent, and what is known about them."""

    user_id: int
    conversation_id: int
    message: str
    lang: Lang
    today: dt.date
    #: Names of the services the member saved as theirs.
    services: tuple[str, ...] = ()


@dataclass(slots=True)
class TurnDeps:
    """What the loop runs on."""

    model: ChatModel
    tools: Toolbox
    profile: Profile
    token: str
    session_factory: sessionmaker[Session]
    #: Whether the chat toggle is still on; asked before every step.
    toggle_on: Callable[[], bool]
    #: The turn's place in the queue; the cut-off clock starts once it is promoted.
    #: Released when the turn ends. None runs at once (no queue).
    ticket: Ticket | None = None
    #: How long to wait for the slot before the turn ends as busy.
    queue_wait_seconds: float = 120.0
    #: This many declined turns in a row lock the conversation.
    decline_lock: int = 3
    #: Cut-off after the turn starts running; the router passes ``[chat] turn_deadline_seconds``.
    deadline_seconds: float = 45.0
    clock: Callable[[], float] = time.monotonic
    #: The turn's debug trace; set only for an admin with the debug toggle on.
    debug: DebugTrace | None = None


class _Expired(Exception):  # noqa: N818 - control flow, not an error
    """The turn ran past its cut-off."""


@dataclass(slots=True)
class _State:
    outcome: str = ""
    reply: list[str] = field(default_factory=list)
    tool_log: list[dict[str, Any]] = field(default_factory=list)
    result_ids: list[int] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    tool_calls: int = 0
    declined: bool = False
    decline_reason: str | None = None
    error: Failed | None = None
    requested: float = 0.0
    started: float = 0.0
    first_cards: float | None = None
    #: Ids tools returned in this conversation, and the names to show for them.
    allowed: set[int] = field(default_factory=set)
    names: dict[int, str] = field(default_factory=dict)
    #: One line on why the turn ended as it did (the debug trace's "why").
    why: str = ""
    #: Milliseconds each tool call took, by call id (kept only in debug mode).
    tool_ms: dict[str, int] = field(default_factory=dict)
    #: The last tool call, if it was a ``find`` that found nothing the member
    #: meant: its query. Cleared by any other call.
    unfound: str | None = None


# --- the loop -------------------------------------------------------------


async def run_turn(deps: TurnDeps, inp: TurnInput) -> AsyncIterator[Event]:
    """Run one turn, yielding its events. Always ends with ``Done``, unless closed early."""
    state = _State(requested=deps.clock())
    recorded = False
    try:
        try:
            yield TurnStarted(inp.conversation_id, deps.profile.label, inp.lang)
            if deps.ticket is not None:
                async for position in deps.ticket.wait(deps.queue_wait_seconds):
                    yield Queued(position)
            state.started = deps.clock()
            async for event in _steps(deps, inp, state):
                yield event
        except QueueTimeout:
            logger.warning("chat turn gave up waiting in the queue")
            state.outcome = "busy"
            state.why = f"gave up waiting in the queue after {deps.queue_wait_seconds:g} s"
            state.error = _failure("busy", inp.lang)
        except ModelTimeout as error:
            logger.warning("chat model timed out")
            state.outcome = "timeout"
            after = f" within {error.seconds:g} s" if error.seconds else ""
            state.why = f"the model did not answer{after} (provider_timeout_seconds)"
            state.error = _failure("timeout", inp.lang)
        except ModelUnavailable:
            logger.warning("chat model unavailable")
            state.outcome = "unavailable"
            state.why = "the model was unavailable (ModelUnavailable)"
            state.error = _failure("unavailable", inp.lang)
        except ChatModelError as error:
            logger.warning("chat model failed: %s", error)
            state.outcome = "model_error"
            state.why = f"the model call failed ({type(error).__name__})"
            state.error = _failure("model_error", inp.lang)
        except Exception as error:
            logger.exception("chat turn failed")
            state.outcome = "failed"
            state.why = f"the turn raised {type(error).__name__}"
            state.error = _failure("internal", inp.lang)
        _release(deps)  # the slot is free as soon as the model is done
        end = _finish_trace(deps, state)
        turn_id = _record(deps, inp, state)
        recorded = True
        if end is not None:
            yield end
        if state.error is not None:
            yield state.error
        yield Done(state.outcome, turn_id, _ms(state.started or state.requested, deps.clock()))
    finally:
        _release(deps)
        if not recorded:
            # Closed from outside: the client went away or the server is stopping.
            state.outcome = state.outcome or "cancelled"
            state.why = state.why or "the client went away or the server stopped"
            try:
                _finish_trace(deps, state)
                _record(deps, inp, state)
            except Exception:
                logger.exception("recording a cancelled chat turn failed")


def _release(deps: TurnDeps) -> None:
    if deps.ticket is not None:
        deps.ticket.release()


def _failure(code: str, lang: Lang) -> Failed:
    return Failed(code, _ERROR_MESSAGES[lang][code])


def _finish_trace(deps: TurnDeps, state: _State) -> DebugEvent | None:
    """Close the debug trace, if there is one, with the outcome and why."""
    if deps.debug is None:
        return None
    return deps.debug.finish(
        state.outcome,
        state.why,
        _ms(state.started or state.requested, deps.clock()),
    )


def _ms(start: float, end: float) -> int:
    return max(0, int((end - start) * 1000))


async def _steps(deps: TurnDeps, inp: TurnInput, state: _State) -> AsyncIterator[Event]:
    profile = deps.profile
    lang = inp.lang
    deadline = state.started + deps.deadline_seconds
    capabilities = profile.capabilities
    advice = capabilities.advice

    prefix, specs, messages = await _begin(deps, inp, state)
    trace = deps.debug
    if trace is not None:
        yield trace.begin(
            ms_queued=_ms(state.requested, state.started), prefix=prefix, tools_offered=len(specs)
        )
    explain = False
    try:
        step = 0  # steps counted against max_steps
        lookups = 0  # find-only steps, which are not
        while step < capabilities.max_steps:
            number = step + lookups + 1  # the model call being made, for the trace
            if not deps.toggle_on():
                state.outcome = "stopped"
                state.why = f"the chat toggle went off before step {number}"
                return
            request = ModelRequest(
                system=prefix, messages=tuple(messages), tools=() if explain else specs
            )
            got = await _model_step(deps, state, request, deadline)
            if trace is not None:
                yield trace.step(
                    number,
                    messages=len(request.messages),
                    tools=len(request.tools),
                    max_tokens=request.max_output_tokens,
                    explain=explain,
                    text=got.text,
                    calls=[{"id": c.id, "name": c.name, "args": c.args} for c in got.calls],
                    finish=got.finish,
                    input_tokens=got.usage.input,
                    cached_tokens=got.usage.cached_read,
                    output_tokens=got.usage.output,
                    ms=got.ms,
                )

            if explain:
                answer = _grounded(got.text, state, inp)
                if answer is not None:
                    state.reply.append(answer.text)
                    yield answer
                    state.outcome = "answered"
                    state.why = f"step {number}: the explain step produced a grounded answer"
                else:
                    state.why = (
                        f"step {number}: the explain text had nothing groundable to show; "
                        "the listing stands"
                    )
                return

            if not got.calls:
                notice, reason = _plain_reply(got.text, advice, state, inp)
                if notice is None:
                    state.outcome = "not_found" if state.unfound else "empty"
                    state.why = (
                        f"step {number}: the model made no tool call and its text was "
                        f"not a usable reply \u2192 {state.outcome}"
                    )
                    yield _say(state, _empty_notice(state, lang), "notice")
                else:
                    state.outcome = {"decline": "declined", "question": "clarified"}.get(
                        notice.kind, "answered"
                    )
                    state.why = (
                        f"step {number}: the model made no tool call; its text was a "
                        f"{notice.kind} \u2192 {state.outcome}"
                    )
                    state.declined = notice.kind == "decline"
                    state.decline_reason = reason if state.declined else None
                    state.reply.append(notice.text)
                    yield notice
                return

            if not deps.toggle_on():
                state.outcome = "stopped"
                state.why = f"the chat toggle went off before running the tools of step {number}"
                return
            room = max(0, MAX_TOOL_CALLS - state.tool_calls)
            run, skipped = got.calls[:room], got.calls[room:]
            rewrites: dict[str, str] = {}
            for index, call in enumerate(run):
                fixed, note = genre_from_query(call.name, call.args)
                if note is not None:
                    rewrites[call.id] = note
                    run[index] = ToolCallDone(call.id, call.name, fixed)
            for call in run:
                yield Status(
                    call.id,
                    call.name,
                    status_label(call.name, lang),
                    pills(call.name, call.args, lang),
                )
            results = await _run_calls(deps, state, run, deadline)
            outcomes: list[tuple[ToolCallDone, BridgeToolResult]] = list(
                zip(run, results, strict=True)
            )
            outcomes += [
                (call, BridgeToolResult("Too many tool calls this turn.", [], is_error=True))
                for call in skipped
            ]
            messages += [ToolCall(c.id, c.name, c.args) for c, _ in outcomes]
            # The model's name-based calls now carry the id they resolved to: pills,
            # chips and the catalog link use it, so a re-run never resolves again.
            for index, (call, result) in enumerate(outcomes):
                fixed_call, note = _resolved_call(call, result)
                if note is not None:
                    rewrites[call.id] = note
                    outcomes[index] = (fixed_call, result)
            # On a slow profile the model (and the debug trace) get a compacted copy;
            # the cards shown to the member are untouched.
            budget = capabilities.max_tool_result_chars
            sent = {
                c.id: r.text if r.is_error else compact_result(c.name, r.text, budget)
                for c, r in outcomes
            }
            messages += [ToolResultMessage(c.id, sent[c.id], r.is_error) for c, r in outcomes]

            listed = [
                (c, r)
                for c, r in outcomes
                if c.name in LISTING_TOOLS and not r.is_error and not _json(r.text).get("not_found")
            ]
            for call, result in outcomes:
                state.tool_log.append({"name": call.name, "args": call.args})
                before = set(state.allowed) if trace is not None else set()
                _remember(state, inp, call, result)
                if trace is not None:
                    yield trace.tool(
                        number,
                        call_id=call.id,
                        name=call.name,
                        args=call.args,
                        text=sent[call.id],
                        is_error=result.is_error,
                        card_ids=[c["id"] for c in result.cards if isinstance(c.get("id"), int)],
                        listing=call.name in LISTING_TOOLS and not result.is_error,
                        added=sorted(state.allowed - before),
                        ms=state.tool_ms.get(call.id, 0),
                        rewritten=rewrites.get(call.id),
                    )
            if not listed:
                # A lookup: the model may use it in the next step.
                if lookups < MAX_LOOKUP_STEPS and all(c.name == "find" for c, _ in outcomes):
                    lookups += 1
                else:
                    step += 1
                continue

            for call, result in listed:
                async for event in _show(deps, inp, state, call, result):
                    yield event
            if advice and step + 1 < capabilities.max_steps:
                explain = True
                step += 1
                continue
            state.outcome = "listed"
            state.why = (
                f"step {number}: {', '.join(dict.fromkeys(c.name for c, _ in listed))} "
                "returned cards, shown to the member"
            )
            return
        # Every step was a lookup, or the model never got to explain.
        if not state.result_ids:
            state.outcome = "not_found" if state.unfound else "exhausted"
            state.why = f"every step was a lookup and nothing was listed \u2192 {state.outcome}"
            yield _say(state, _empty_notice(state, lang), "notice")
        else:
            state.outcome = "listed"
            state.why = f"max steps reached with {len(state.result_ids)} results"
    except _Expired:
        state.outcome = "truncated"
        state.why = f"deadline hit after {deps.deadline_seconds:g} s"
        logger.info("chat turn cut off after %.0fs", deps.deadline_seconds)
        yield _say(state, NOTICES[lang]["slow"], "notice")


def _say(state: _State, text: str, kind: str, call_id: str | None = None) -> Text:
    state.reply.append(text)
    return Text(text, kind, call_id=call_id)


async def _begin(
    deps: TurnDeps, inp: TurnInput, state: _State
) -> tuple[str, tuple[Any, ...], list[Message]]:
    """The fixed prefix, the tools, and the messages: history, then this message."""
    prefix = await deps.tools.prefix()
    specs = tuple(await deps.tools.specs())
    with deps.session_factory() as session:
        turns = replay(session, inp.user_id, inp.conversation_id)
        earlier = [i for turn in turns for i in (turn.result_ids or []) if isinstance(i, int)]
        titles = facts.title_names(session, earlier)
    for title_id, (name_en, name_he, _year) in titles.items():
        state.names[title_id] = facts.pick_name(name_en, name_he, inp.lang)
    # Everything the tools showed in this conversation may be linked again.
    state.allowed.update(earlier)
    shown = {i: (facts.pick_name(en, he, inp.lang), year) for i, (en, he, year) in titles.items()}
    messages: list[Message] = history_messages(turns, shown)
    messages.append(user_message(inp.message, inp.today, inp.lang, inp.services))
    return prefix, specs, messages


# --- one model step ----------------------------------------------------------


@dataclass(slots=True)
class _Step:
    text: str
    calls: list[ToolCallDone]
    #: What this step alone used, how it ended and how long it took (debug mode only).
    usage: Usage = field(default_factory=Usage)
    finish: str = ""
    ms: int = 0


async def _within[T](awaitable: Awaitable[T], deadline: float, clock: Callable[[], float]) -> T:
    remaining = deadline - clock()
    if remaining <= 0:
        # Never started (a coroutine) or already running (a future): drop it either way.
        for method in ("close", "cancel"):
            drop = getattr(awaitable, method, None)
            if drop is not None:
                drop()
                break
        raise _Expired
    try:
        return await asyncio.wait_for(awaitable, remaining)
    except TimeoutError:
        raise _Expired from None


async def _next_part(stream: ModelStream) -> Any:
    try:
        return await stream.__anext__()
    except StopAsyncIteration:
        return None


async def _model_step(
    deps: TurnDeps, state: _State, request: ModelRequest, deadline: float
) -> _Step:
    began = deps.clock() if deps.debug is not None else 0.0
    stream = await _within(deps.model.stream(request), deadline, deps.clock)
    text: list[str] = []
    calls: list[ToolCallDone] = []
    finish = ""
    try:
        while True:
            part = await _within(_next_part(stream), deadline, deps.clock)
            if part is None:
                break
            if isinstance(part, TextDelta):
                text.append(part.text)
            elif isinstance(part, ToolCallDone):
                calls.append(part)
        usage = stream.usage
        state.usage = Usage(
            input=state.usage.input + usage.input,
            cached_read=state.usage.cached_read + usage.cached_read,
            cache_write=state.usage.cache_write + usage.cache_write,
            output=state.usage.output + usage.output,
        )
        if deps.debug is not None:
            finish = str(stream.stop)
    finally:
        # The member may have left, or the clock run out: either way, let go of the model.
        await stream.aclose()
    if deps.debug is None:
        return _Step("".join(text), calls)
    return _Step("".join(text), calls, usage, finish, _ms(began, deps.clock()))


# --- tools --------------------------------------------------------------------


async def _safe_call(deps: TurnDeps, call: ToolCallDone) -> BridgeToolResult:
    try:
        return await deps.tools.call(deps.token, call.name, call.args)
    except Exception:
        logger.exception("chat tool %s failed", call.name)
        return BridgeToolResult(f"The {call.name} tool failed.", [], is_error=True)


async def _timed_call(deps: TurnDeps, state: _State, call: ToolCallDone) -> BridgeToolResult:
    """``_safe_call``, noting how long it took (debug mode)."""
    began = deps.clock()
    try:
        return await _safe_call(deps, call)
    finally:
        state.tool_ms[call.id] = _ms(began, deps.clock())


async def _run_calls(
    deps: TurnDeps, state: _State, calls: list[ToolCallDone], deadline: float
) -> list[BridgeToolResult]:
    """Run the calls together; the first to fail does not hold the others back."""
    if not calls:
        return []
    state.tool_calls += len(calls)
    run = _timed_call if deps.debug is not None else None
    return list(
        await _within(
            asyncio.gather(*(run(deps, state, c) if run else _safe_call(deps, c) for c in calls)),
            deadline,
            deps.clock,
        )
    )


def _empty_notice(state: _State, lang: Lang) -> str:
    """Why nothing came of the turn: a name not found, or no search at all."""
    if state.unfound:
        return not_found_notice(lang, state.unfound)
    return NOTICES[lang]["empty"]


_MEANT_SHARE = 0.7


def _meant(query: str, found: Mapping[str, Any]) -> bool:
    """Whether a ``find`` result holds a person, or a title the query names."""
    if found.get("people"):
        return True
    wanted = fold_he(query.casefold()).strip()
    for title in found.get("titles") or []:
        if not isinstance(title, dict):
            continue
        for key in ("name", "name_he"):
            name = title.get(key)
            if not isinstance(name, str):
                continue
            folded = fold_he(name.casefold()).strip()
            # The query must be most of the name: "בית טרנטינו-פיק" contains
            # "טרנטינו" but is not what a member asking for Tarantino meant.
            if wanted and wanted in folded and len(wanted) >= _MEANT_SHARE * len(folded):
                return True
    return False


def _json(text: str) -> Mapping[str, Any]:
    try:
        loaded = json.loads(text)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


#: Tool argument that holds a name, and the id argument it stands in for.
_NAME_ARGS: dict[str, tuple[str, str]] = {
    "similar_to": ("title", "title_id"),
    "search_titles": ("person", "person_id"),
}


def _resolved_call(call: ToolCallDone, result: BridgeToolResult) -> tuple[ToolCallDone, str | None]:
    """A name-based call as the id-based call it resolved to, and a note for the trace."""
    pair = _NAME_ARGS.get(call.name)
    if pair is None or result.is_error:
        return call, None
    name_key, id_key = pair
    name = call.args.get(name_key)
    if not isinstance(name, str):
        return call, None
    answer = _json(result.text)
    resolved = answer.get("resolved")
    if not isinstance(resolved, dict) or not isinstance(resolved.get("id"), int):
        return call, f"{name!r} \u2192 not found"
    args = {k: v for k, v in call.args.items() if k != name_key}
    args[id_key] = resolved["id"]
    note = f"{name!r} \u2192 {resolved['id']}"
    also = answer.get("also")
    if isinstance(also, list) and also:
        note += f" (also {json.dumps(also, ensure_ascii=False)})"
    return ToolCallDone(call.id, call.name, args), note


def _remember(state: _State, inp: TurnInput, call: ToolCallDone, result: BridgeToolResult) -> None:
    """Note the titles a tool returned: they may now be named and linked."""
    state.unfound = None
    if call.name == "find" and not result.is_error:
        query = call.args.get("query")
        if isinstance(query, str) and query.strip() and not _meant(query, _json(result.text)):
            state.unfound = query.strip()
    if result.is_error:
        return
    answer = _json(result.text)
    not_found = answer.get("not_found")
    if call.name in _NAME_ARGS and isinstance(not_found, str) and not_found.strip():
        state.unfound = not_found.strip()
    resolved = answer.get("resolved")
    if isinstance(resolved, dict) and isinstance(resolved.get("id"), int):
        title = resolved.get("title")
        if call.name == "similar_to" and isinstance(title, str):
            state.allowed.add(resolved["id"])
            state.names[resolved["id"]] = title
    for card in result.cards:
        title_id = card.get("id")
        if isinstance(title_id, int):
            state.allowed.add(title_id)
            state.names[title_id] = facts.pick_name(
                card.get("name_en"), card.get("name_he"), inp.lang
            )
    if call.name == "find":
        for found in _json(result.text).get("titles") or []:
            if isinstance(found, dict) and isinstance(found.get("id"), int):
                state.allowed.add(found["id"])
                state.names[found["id"]] = facts.pick_name(
                    found.get("name"), found.get("name_he"), inp.lang
                )


# --- what the member sees ----------------------------------------------------------


async def _show(
    deps: TurnDeps, inp: TurnInput, state: _State, call: ToolCallDone, result: BridgeToolResult
) -> AsyncIterator[Event]:
    """The cards of a listing call, then the server's own words about them."""
    lang = inp.lang
    cards = result.cards[:MAX_CHAT_RESULTS]
    total = _json(result.text).get("total")
    with deps.session_factory() as session:
        href = catalog_href(call.name, call.args, lambda names: facts.genre_ids(session, names))
        seed_title, person = _names_for(session, call, lang)
        why_facts = _why_facts(session, inp, call, cards, seed_title)
    if state.first_cards is None:
        state.first_cards = deps.clock()
    for card in cards:
        if isinstance(card.get("id"), int) and card["id"] not in state.result_ids:
            state.result_ids.append(card["id"])
    yield Results(
        call.id,
        call.name,
        cards,
        total if isinstance(total, int) else len(cards),
        href,
        refine_chips(call.name, call.args, lang),
        dict(call.args),
        pageable=call.name in PAGED_TOOLS,
    )
    line = cut(plain(heading(call.name, call.args, lang, seed_title=seed_title, person=person)))
    state.reply.append(line)
    yield Text(line, "heading", call_id=call.id)
    if not deps.profile.capabilities.advice:
        reason = why(call.name, call.args, lang, why_facts)
        if reason:
            reason = cut(plain(reason))
            state.reply.append(reason)
            yield Text(reason, "why", call_id=call.id)


def _names_for(session: Session, call: ToolCallDone, lang: Lang) -> tuple[str | None, str | None]:
    """The title ``similar_to`` started from and the person ``person_id`` means."""
    seed_title: str | None = None
    seed_id = call.args.get("title_id")
    if call.name == "similar_to" and isinstance(seed_id, int):
        found = facts.title_names(session, [seed_id]).get(seed_id)
        seed_title = facts.pick_name(found[0], found[1], lang) or None if found else None
    person: str | None = None
    person_id = call.args.get("person_id")
    if isinstance(person_id, int):
        person = facts.person_name(session, person_id, lang)
    return seed_title, person


def _why_facts(
    session: Session,
    inp: TurnInput,
    call: ToolCallDone,
    cards: list[dict[str, Any]],
    seed_title: str | None,
) -> WhyFacts:
    favourite: str | None = None
    rating: int | None = None
    for card in cards:
        seed = card.get("seed")
        if isinstance(seed, dict) and seed.get("name"):
            favourite = str(seed["name"])
            raw = seed.get("rating")
            rating = raw if isinstance(raw, int) else None
            break
    person = None
    if seed_title is None and favourite is None:
        ids = [c["id"] for c in cards if isinstance(c.get("id"), int)]
        person = facts.liked_person(session, inp.user_id, ids, inp.lang)
    return WhyFacts(
        seed_title=seed_title,
        favourite=favourite,
        favourite_rating=rating,
        liked_person=person[0] if person else None,
        liked_role=person[1] if person else None,
    )


def _grounded(text: str, state: _State, inp: TurnInput, kind: str = "answer") -> Text | None:
    cleaned, links = ground(text, state.allowed, state.names)
    if not cleaned:
        return None
    return Text(cleaned, kind, links)


def _plain_reply(
    text: str, advice: bool, state: _State, inp: TurnInput
) -> tuple[Text | None, str | None]:
    """What the model said without calling a tool, and why it is a decline if it is.

    The outcome decides a decline, not the wording: a turn with no tool call whose
    text may not be shown is off-topic, and the member sees the server's sentence.
    Shown: a short clarifying question, a greeting's prompt, an advice answer.
    ``None`` (an empty turn) only when an earlier step looked something up.
    """
    cleaned = plain(text)
    lang = inp.lang
    match = decline_match(cleaned)
    if match is not None:
        if not (state.tool_calls or state.tool_log) and is_greeting(inp.message):
            # a bare greeting answered with the decline is not off-topic
            return Text(NOTICES[lang]["greeting"], "question"), None
        return Text(DECLINES[lang], "decline"), match
    if cleaned.endswith(("?", "\uff1f")) and len(cleaned) <= MAX_QUESTION_CHARS:
        return _grounded(cleaned, state, inp, "question"), None
    if advice and cleaned:
        return _grounded(cleaned, state, inp), None
    if state.tool_calls or state.tool_log:
        return None, None  # it looked something up and found nothing: on-topic
    if is_greeting(cleaned) or is_greeting(inp.message):
        return Text(NOTICES[lang]["greeting"], "question"), None
    return Text(DECLINES[lang], "decline"), "no_tool"


# --- the record -----------------------------------------------------------------------


def _record(
    deps: TurnDeps,
    inp: TurnInput,
    state: _State,
    *,
    counts: bool = True,
    profile_key: str | None = None,
) -> int | None:
    """Store the turn and add it to the day's usage. Returns the turn's id.

    ``counts`` false is for the instant paths, which cost no quota.
    """
    now = deps.clock()
    cost = cost_micro_usd(deps.profile.price, state.usage)
    # Only set when there is a trace: an explicit None would store a JSON null.
    extra: dict[str, Any] = {"debug": deps.debug.as_json()} if deps.debug is not None else {}
    with deps.session_factory() as session:
        conversation = session.get(ChatConversation, inp.conversation_id)
        if conversation is None:  # deleted while the turn ran
            return None
        turn = append_turn(
            session,
            conversation,
            message=inp.message,
            reply=" ".join(state.reply),
            tool_calls=state.tool_log,
            result_ids=state.result_ids,
            outcome=state.outcome,
            profile_key=profile_key or deps.profile.key,
            ms_first_cards=(
                _ms(state.started, state.first_cards) if state.first_cards is not None else None
            ),
            ms_done=_ms(state.started or state.requested, now),
            ms_queued=_ms(state.requested, state.started) if state.started else None,
            input_tokens=state.usage.input,
            cached_tokens=state.usage.cached_read,
            output_tokens=state.usage.output,
            cost_micro_usd=cost,
            **extra,
        )
        record_usage(
            session,
            inp.user_id,
            turns=0 if _free(state) or not counts else 1,
            declines=1 if state.declined else 0,
            cost_micro_usd=cost,
        )
        lock_on_decline_streak(session, conversation, deps.decline_lock)
        chat_metrics.observe_turn(
            outcome=state.outcome,
            decline_reason=state.decline_reason,
            profile=deps.profile.key,
            first_cards_seconds=(
                turn.ms_first_cards / 1000 if turn.ms_first_cards is not None else None
            ),
            done_seconds=(turn.ms_done or 0) / 1000 if state.started and not _free(state) else None,
            output_tokens=state.usage.output,
        )
        return turn.id


def _free(state: _State) -> bool:
    """Turns that cost the member nothing: the model was down, or never got to run."""
    return state.outcome in {"unavailable", "busy"} or (
        state.outcome == "cancelled" and not state.started
    )
