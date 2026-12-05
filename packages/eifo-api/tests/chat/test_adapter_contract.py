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

import pytest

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


HARNESSES = [Harness("fake", lambda turn: FakeChatModel([turn]))]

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
    usage = Usage(input=11, cached_read=22, cache_write=33, output=44)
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
