"""What every ChatModel adapter must do, run over recorded streams.

Ticket 3 (the openai adapter) and later adapters add a ``Harness`` to
``HARNESSES`` that builds a model replaying a recorded wire stream for a
``Turn``; the same assertions then apply to them.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from anthropic_fakes import anthropic_model_with
from openai_fakes import model_with

from eifo_api.chat import (
    ChatModel,
    ModelRequest,
    TextDelta,
    ToolCallArgsDelta,
    ToolCallDone,
    ToolCallStart,
    Usage,
    UserText,
)
from eifo_api.chat.messages import Part, StopReason
from eifo_api.chat.models.fake import FakeChatModel, Turn


@dataclass(frozen=True)
class Harness:
    name: str
    #: Build a model whose next stream is the recording of ``turn``.
    make: Callable[[Turn], ChatModel]
    #: Whether the wire format reports cache writes (Chat Completions does not).
    reports_cache_write: bool = True


def _openai_chunks(turn: Turn) -> list[dict[str, Any]]:
    """The wire recording of ``turn``: llama-server's Chat Completions chunks."""

    def chunk(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
        return {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }

    out: list[dict[str, Any]] = []
    index: dict[str, int] = {}
    for part in turn.parts:
        if isinstance(part, TextDelta):
            out.append(chunk({"content": part.text}))
        elif isinstance(part, ToolCallStart):
            index[part.id] = len(index)
            call = {"index": index[part.id], "id": part.id, "function": {"name": part.name}}
            out.append(chunk({"tool_calls": [call]}))
        elif isinstance(part, ToolCallArgsDelta) and part.delta:
            call = {"index": index[part.id], "function": {"arguments": part.delta}}
            out.append(chunk({"tool_calls": [call]}))
    reason = {
        "done": "stop",
        "tools": "tool_calls",
        "length": "length",
        "refused": "content_filter",
    }
    out.append(chunk({}, reason[turn.stop]))
    u = turn.usage
    out.append(
        {
            "id": "c",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "m",
            "choices": [],
            "usage": {
                "prompt_tokens": u.input + u.cached_read,
                "completion_tokens": u.output,
                "total_tokens": u.input + u.cached_read + u.output,
                "prompt_tokens_details": {"cached_tokens": u.cached_read},
            },
        }
    )
    return out


def _openai_model(turn: Turn) -> ChatModel:
    model, _ = model_with([_openai_chunks(turn)])
    return model


def _anthropic_events(turn: Turn) -> list[dict[str, Any]]:
    """The wire recording of ``turn``: Messages API stream events."""
    u = turn.usage
    out: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "m",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": u.input,
                    "cache_read_input_tokens": u.cached_read,
                    "cache_creation_input_tokens": u.cache_write,
                    "output_tokens": 1,
                },
            },
        }
    ]
    index = -1
    for part in turn.parts:
        if isinstance(part, TextDelta):
            index += 1
            out.append(
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "text", "text": ""},
                }
            )
            out.append(
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "text_delta", "text": part.text},
                }
            )
            out.append({"type": "content_block_stop", "index": index})
        elif isinstance(part, ToolCallStart):
            index += 1
            block = {"type": "tool_use", "id": part.id, "name": part.name, "input": {}}
            out.append({"type": "content_block_start", "index": index, "content_block": block})
        elif isinstance(part, ToolCallArgsDelta):
            out.append(
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "input_json_delta", "partial_json": part.delta},
                }
            )
        elif isinstance(part, ToolCallDone):
            out.append({"type": "content_block_stop", "index": index})
    reason = {"done": "end_turn", "tools": "tool_use", "length": "max_tokens", "refused": "refusal"}
    out.append(
        {
            "type": "message_delta",
            "delta": {"stop_reason": reason[turn.stop], "stop_sequence": None},
            "usage": {"output_tokens": u.output},
        }
    )
    out.append({"type": "message_stop"})
    return out


def _anthropic_model(turn: Turn) -> ChatModel:
    model, _ = anthropic_model_with([_anthropic_events(turn)])
    return model


HARNESSES = [
    Harness("fake", lambda turn: FakeChatModel([turn])),
    Harness("openai", _openai_model, reports_cache_write=False),
    Harness("anthropic", _anthropic_model),
]

REQUEST = ModelRequest(system="s", messages=(UserText("hi"),))
ARGS = {"genre": "drama", "year": 2019}


def _call_parts(split: int | None = None) -> tuple[Part, ...]:
    raw = json.dumps(ARGS)
    cut = len(raw) // 2 if split is None else split
    return (
        TextDelta("looking"),
        ToolCallStart("c1", "search"),
        ToolCallArgsDelta("c1", raw[:cut]),
        ToolCallArgsDelta("c1", raw[cut:]),
        ToolCallDone("c1", "search", ARGS),
    )


async def _run(model: ChatModel) -> tuple[list[Part], Usage, StopReason]:
    stream = await model.stream(REQUEST)
    parts = [p async for p in stream]
    return parts, stream.usage, stream.stop


@pytest.fixture(params=HARNESSES, ids=lambda h: h.name)
def harness(request: pytest.FixtureRequest) -> Harness:
    return request.param  # type: ignore[no-any-return]


def test_part_order(harness: Harness) -> None:
    model = harness.make(Turn(_call_parts(), stop="tools"))
    parts, _, _ = asyncio.run(_run(model))
    kinds = [type(p) for p in parts]
    assert kinds == [
        TextDelta,
        ToolCallStart,
        ToolCallArgsDelta,
        ToolCallArgsDelta,
        ToolCallDone,
    ]


@pytest.mark.parametrize("cut", range(len(json.dumps(ARGS)) + 1))
def test_args_deltas_split_anywhere(harness: Harness, cut: int) -> None:
    model = harness.make(Turn(_call_parts(cut), stop="tools"))
    parts, _, _ = asyncio.run(_run(model))
    joined = "".join(p.delta for p in parts if isinstance(p, ToolCallArgsDelta))
    done = [p for p in parts if isinstance(p, ToolCallDone)]
    assert json.loads(joined) == done[0].args == ARGS


def test_usage_mapping(harness: Harness) -> None:
    usage = Usage(
        input=11, cached_read=22, cache_write=33 if harness.reports_cache_write else 0, output=44
    )
    model = harness.make(Turn((TextDelta("x"),), usage=usage))
    _, got, _ = asyncio.run(_run(model))
    assert got == usage


@pytest.mark.parametrize("stop", ["done", "tools", "length", "refused"])
def test_stop_mapping(harness: Harness, stop: StopReason) -> None:
    model = harness.make(Turn((TextDelta("x"),), stop=stop))
    _, _, got = asyncio.run(_run(model))
    assert got == stop


def test_usage_and_stop_unavailable_before_the_end(harness: Harness) -> None:
    async def go() -> None:
        stream = await harness.make(Turn((TextDelta("x"),))).stream(REQUEST)
        try:
            with pytest.raises(RuntimeError):
                _ = stream.usage
            with pytest.raises(RuntimeError):
                _ = stream.stop
        finally:
            await stream.aclose()

    asyncio.run(go())


def test_warm_is_callable(harness: Harness) -> None:
    model = harness.make(Turn())
    asyncio.run(model.warm(REQUEST))


def test_has_label_and_capabilities(harness: Harness) -> None:
    model = harness.make(Turn())
    assert model.label
    assert model.capabilities.max_steps >= 1
