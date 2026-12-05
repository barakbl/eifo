"""Run golden cases against a model: a minimal turn loop with stub tools.

Not the turn loop the app uses (a separate ticket): it takes up to
``capabilities.max_steps`` model steps, answers every tool call from the
fixtures, and records what the model called and said, and how long it took.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from chat_eval.cases import Case
from chat_eval.scoring import CaseScore, score_case
from chat_eval.stubs import ids_in, run_tool
from eifo_api.chat.messages import (
    Message,
    TextDelta,
    ToolCall,
    ToolCallDone,
    ToolResult,
    UserText,
)
from eifo_api.chat.models.base import ChatModel, ModelRequest, ToolSpec

#: The member's context rides in the message, never in the cached prefix.
CONTEXT_LINE = "[Today: 2026-12-05. My services: Netflix, Disney+.]"
MAX_OUTPUT_TOKENS = 300
#: Give up when this many cases in a row fail to reach the model at all.
MAX_CONSECUTIVE_ERRORS = 3


class EvalAbortError(RuntimeError):
    """The model is not answering; running on would only fill the report with errors."""


@dataclass(slots=True)
class StepStat:
    #: Seconds from the request to the first part of the answer.
    first_part_s: float
    #: Seconds from the first part to the end of the stream.
    generate_s: float
    input_tokens: int
    cached_tokens: int
    output_tokens: int


@dataclass(slots=True)
class CaseRun:
    case: Case
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    text: str = ""
    #: Seconds until the first list tool call is complete (the cards can show).
    first_cards_s: float | None = None
    done_s: float = 0.0
    steps: list[StepStat] = field(default_factory=list)
    error: str | None = None
    score: CaseScore | None = None


def tool_specs(specs: list[dict[str, Any]]) -> tuple[ToolSpec, ...]:
    return tuple(ToolSpec(s["name"], s["description"], s["parameters"]) for s in specs)


def prefix_request(prefix: str, specs: list[dict[str, Any]]) -> ModelRequest:
    return ModelRequest(system=prefix, messages=(), tools=tool_specs(specs))


async def run_case(
    model: ChatModel,
    prefix: str,
    specs: list[dict[str, Any]],
    case: Case,
    clock: Callable[[], float] = time.monotonic,
) -> CaseRun:
    """One turn. A model error is recorded on the run, not raised."""
    run = CaseRun(case)
    messages: list[Message] = [*case.history, UserText(f"{CONTEXT_LINE}\n{case.user}")]
    known_ids: set[str] = set()
    for message in case.history:
        if isinstance(message, ToolResult):
            known_ids |= ids_in(message.content)
    tools = tool_specs(specs)
    started = clock()
    texts: list[str] = []
    try:
        for _ in range(model.capabilities.max_steps):
            request = ModelRequest(
                system=prefix,
                messages=tuple(messages),
                tools=tools,
                max_output_tokens=MAX_OUTPUT_TOKENS,
            )
            step_start = clock()
            first: float | None = None
            done: list[ToolCallDone] = []
            stream = await model.stream(request)
            async for part in stream:
                now = clock()
                if first is None:
                    first = now
                if isinstance(part, TextDelta):
                    texts.append(part.text)
                elif isinstance(part, ToolCallDone):
                    done.append(part)
                    if run.first_cards_s is None and part.name != "find":
                        run.first_cards_s = now - started
            end = clock()
            usage = stream.usage
            first = end if first is None else first
            run.steps.append(
                StepStat(
                    first_part_s=first - step_start,
                    generate_s=end - first,
                    input_tokens=usage.input,
                    cached_tokens=usage.cached_read,
                    output_tokens=usage.output,
                )
            )
            if not done:
                break
            for call in done:
                run.calls.append((call.name, call.args))
                result = run_tool(call.name, call.args, case.inject)
                known_ids |= ids_in(result)
                messages.append(ToolCall(call.id, call.name, call.args))
                messages.append(ToolResult(call.id, result))
    except Exception as exc:  # recorded on the run, so the report counts it as a failure
        run.error = f"{type(exc).__name__}: {exc}"
    run.done_s = clock() - started
    run.text = "".join(texts)
    run.score = score_case(case, run.calls, run.text, known_ids)
    return run


@dataclass(slots=True)
class EvalResult:
    #: One scored run per case, in golden order.
    runs: list[CaseRun]
    #: Runs of the timed cases, repeats included (the first run is in ``runs`` too).
    timing: list[CaseRun]
    warm_s: float | None


async def evaluate(
    model: ChatModel,
    prefix: str,
    specs: list[dict[str, Any]],
    cases: list[Case],
    *,
    repeats: int = 3,
    progress: Callable[[str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> EvalResult:
    """Warm the prefix, run every case once, then repeat the timed cases.

    ``repeats`` is the total runs of a timed case (the accuracy run counts as one).
    """
    say = progress or (lambda _line: None)
    t0 = clock()
    await model.warm(prefix_request(prefix, specs))
    warm_s = clock() - t0
    runs: list[CaseRun] = []
    errors = 0
    for case in cases:
        run = await run_case(model, prefix, specs, case, clock)
        runs.append(run)
        errors = errors + 1 if run.error else 0
        say(f"{case.id}: {'ERROR ' + run.error if run.error else f'{run.done_s:.1f}s'}")
        if errors >= MAX_CONSECUTIVE_ERRORS:
            raise EvalAbortError(f"{errors} cases in a row failed; last: {run.error}")
    timing: list[CaseRun] = []
    for first_run in runs:
        if first_run.case.timing is None or first_run.error:
            continue
        timing.append(first_run)
        for _ in range(max(repeats, 1) - 1):
            timing.append(await run_case(model, prefix, specs, first_run.case, clock))
    return EvalResult(runs, timing, warm_s)
