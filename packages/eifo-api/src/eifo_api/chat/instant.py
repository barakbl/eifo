"""The instant paths: starters, refine chips and an exact title match.

No model, no queue slot and no quota: a fixed tool call runs, and the events are
the ones a model turn emits (``turn``, ``status``, ``results``, ``text``,
``done``), so the client paints them the same way. The turn is stored in the
conversation, with the profile key ``instant`` and no usage counted.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

from eifo_api.chat.bridge import ToolResult
from eifo_api.chat.messages import ToolCallDone
from eifo_api.chat.normalize import genre_from_query
from eifo_api.chat.turn import (
    Done,
    Event,
    Results,
    Status,
    TurnDeps,
    TurnInput,
    TurnStarted,
    _failure,
    _finish_trace,
    _json,
    _ms,
    _record,
    _remember,
    _safe_call,
    _show,
    _State,
)
from eifo_api.chat.wording import LISTING_TOOLS, SUPPORTED_ARGS, Lang, pills, status_label

logger = logging.getLogger("eifo.api.chat")

INSTANT_PROFILE = "instant"
#: Longest message tried as a title.
MAX_TITLE_CHARS = 100
#: Score floor of "best rated": Eifo's combined score, 0-100.
BEST_MIN_SCORE = 70


@dataclass(frozen=True, slots=True)
class Recipe:
    """A starter chip: a fixed listing call."""

    key: str
    label_en: str
    label_he: str
    tool: str
    args: Mapping[str, Any]

    def label(self, lang: Lang) -> str:
        return self.label_en if lang == "en" else self.label_he


def _recipes() -> tuple[Recipe, ...]:
    return (
        Recipe(
            "whats_new_mine",
            "What's new on my services",
            "מה חדש בשירותים שלי",
            "whats_new",
            {"services": ["mine"]},
        ),
        Recipe(
            "top_picks_tonight",
            "Top picks for me tonight",
            "ההמלצות הכי טובות לערב",
            "recommendations",
            {"services": ["mine"]},
        ),
        Recipe(
            "short_comedies",
            "Short comedies",
            "קומדיות קצרות",
            "search_titles",
            {
                "genres": ["Comedy"],
                "max_minutes": 100,
                "type": "movie",
                "services": ["mine"],
                "skip": "listed",
            },
        ),
        # The search has no date filter, so "this month" is the newest arrivals
        # above a score floor.
        Recipe(
            "best_this_month",
            "Best rated this month",
            "המדורגים ביותר החודש",
            "search_titles",
            {"services": ["mine"], "min_score": BEST_MIN_SCORE, "sort": "newest"},
        ),
    )


RECIPES: dict[str, Recipe] = {r.key: r for r in _recipes()}


def clean_refine_args(tool: str, args: Mapping[str, Any]) -> dict[str, Any] | None:
    """The call a refine chip may make: ``None`` for a tool that may not be called."""
    if tool not in LISTING_TOOLS:
        return None
    allowed = SUPPORTED_ARGS.get(tool, frozenset())
    cleaned = {k: v for k, v in args.items() if k in allowed}
    return genre_from_query(tool, cleaned)[0]


async def run_instant(
    deps: TurnDeps,
    inp: TurnInput,
    call: ToolCallDone,
    *,
    outcome: str,
    only_title: int | None = None,
) -> AsyncIterator[Event]:
    """Run one fixed listing call and show it, then ``Done``. Never takes a slot.

    ``only_title`` keeps just that title's card (the title match) and drops the chips.
    """
    state = _State(requested=deps.clock())
    state.started = state.requested
    recorded = False
    try:
        yield TurnStarted(inp.conversation_id, INSTANT_PROFILE, inp.lang)
        trace = deps.debug
        if trace is not None:
            yield trace.begin(ms_queued=0, prefix=None)
        label = status_label(call.name, inp.lang)
        yield Status(call.id, call.name, label, pills(call.name, call.args, inp.lang))
        try:
            result = await asyncio.wait_for(_safe_call(deps, call), deps.deadline_seconds)
        except TimeoutError:
            result = ToolResult(f"The {call.name} tool timed out.", [], is_error=True)
        state.tool_log.append({"name": call.name, "args": call.args})
        if result.is_error:
            state.outcome = "failed"
            state.why = f"instant: the {call.name} tool failed"
            state.error = _failure("internal", inp.lang)
        else:
            if only_title is not None:
                result = _only(result, only_title)
            before = set(state.allowed) if trace is not None else set()
            _remember(state, inp, call, result)
            if trace is not None:
                yield trace.tool(
                    0,
                    call_id=call.id,
                    name=call.name,
                    args=call.args,
                    text=result.text,
                    is_error=False,
                    card_ids=[c["id"] for c in result.cards if isinstance(c.get("id"), int)],
                    listing=True,
                    added=sorted(state.allowed - before),
                    ms=_ms(state.started, deps.clock()),
                )
            async for event in _show(deps, inp, state, call, result):
                if only_title is not None and isinstance(event, Results):
                    event = dataclasses.replace(event, refine=[])
                yield event
            state.outcome = outcome
            state.why = f"instant: {outcome}, no model step"
        end = _finish_trace(deps, state)
        turn_id = _record(deps, inp, state, counts=False, profile_key=INSTANT_PROFILE)
        recorded = True
        if end is not None:
            yield end
        if state.error is not None:
            yield state.error
        yield Done(state.outcome, turn_id, _ms(state.started, deps.clock()))
    finally:
        if not recorded:
            state.outcome = state.outcome or "cancelled"
            state.why = state.why or "the client went away or the server stopped"
            try:
                _finish_trace(deps, state)
                _record(deps, inp, state, counts=False, profile_key=INSTANT_PROFILE)
            except Exception:
                logger.exception("recording a cancelled instant chat turn failed")


def _only(result: ToolResult, title_id: int) -> ToolResult:
    """The result narrowed to one title."""
    cards = [c for c in result.cards if c.get("id") == title_id]
    body = dict(_json(result.text))
    body["total"] = len(cards)
    return ToolResult(json.dumps(body), cards, is_error=result.is_error)


def title_call(name: str) -> ToolCallDone:
    """The search that shows one title: by name, whether or not it is on a service now."""
    return ToolCallDone("title", "search_titles", {"query": name, "availability": "any"})


def recipe_call(recipe: Recipe) -> ToolCallDone:
    """The recipe's call."""
    return ToolCallDone("recipe", recipe.tool, dict(recipe.args))
