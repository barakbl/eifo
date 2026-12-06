"""One retry on another vendor, only while nothing has been shown."""

from __future__ import annotations

import asyncio

import pytest

from eifo_api.chat import (
    ChatModelError,
    ModelRequest,
    ModelTimeout,
    ModelUnavailable,
    TextDelta,
    Usage,
    UserText,
)
from eifo_api.chat.messages import Part
from eifo_api.chat.models.base import Finish, ModelStream
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.models.fallback import FallbackModel

REQUEST = ModelRequest("s", (UserText("hi"),))


class Failing:
    """A model that fails to open, or fails after ``after`` parts."""

    label = "Primary"

    def __init__(self, error: Exception, after: int | None = None) -> None:
        from eifo_core.settings import ChatCapabilities

        self.capabilities = ChatCapabilities(advice=True, max_steps=4)
        self.error = error
        self.after = after
        self.calls = 0

    async def stream(self, request: ModelRequest) -> ModelStream:
        self.calls += 1
        if self.after is None:
            raise self.error

        async def source() -> object:
            for i in range(self.after or 0):
                yield TextDelta(f"p{i}")
            raise self.error
            yield Finish(Usage(), "done")  # pragma: no cover

        return ModelStream(source())  # type: ignore[arg-type]

    async def warm(self, prefix: ModelRequest) -> None:
        return None


async def run(model: FallbackModel) -> tuple[list[Part], Usage]:
    stream = await model.stream(REQUEST)
    parts = [p async for p in stream]
    return parts, stream.usage


def second() -> FakeChatModel:
    return FakeChatModel([Turn((TextDelta("b"),), usage=Usage(output=3))], label="Second")


def test_healthy_primary_is_used() -> None:
    primary = FakeChatModel([Turn((TextDelta("a"),), usage=Usage(output=1))])
    other = second()
    model = FallbackModel(primary, other)
    parts, usage = asyncio.run(run(model))
    assert parts == [TextDelta("a")] and usage == Usage(output=1)
    assert model.used is primary and other.requests == []


def test_unavailable_on_open_tries_the_second_once() -> None:
    model = FallbackModel(Failing(ModelUnavailable("down")), second())
    parts, usage = asyncio.run(run(model))
    assert parts == [TextDelta("b")] and usage == Usage(output=3)
    assert model.used.label == "Second"


def test_unavailable_before_the_first_part_tries_the_second() -> None:
    model = FallbackModel(Failing(ModelUnavailable("down"), after=0), second())
    parts, _ = asyncio.run(run(model))
    assert parts == [TextDelta("b")]
    assert model.used.label == "Second"


def test_no_retry_after_output_was_shown() -> None:
    other = second()
    model = FallbackModel(Failing(ModelUnavailable("cut"), after=1), other)
    with pytest.raises(ModelUnavailable):
        asyncio.run(run(model))
    assert other.requests == []


def test_a_rejected_request_is_not_retried() -> None:
    other = second()
    model = FallbackModel(Failing(ChatModelError("bad request")), other)
    with pytest.raises(ChatModelError):
        asyncio.run(run(model))
    assert other.requests == []


def test_the_second_failing_is_not_retried_again() -> None:
    model = FallbackModel(Failing(ModelUnavailable("a")), Failing(ModelUnavailable("b")))
    with pytest.raises(ModelUnavailable):
        asyncio.run(run(model))


def test_it_looks_like_the_primary() -> None:
    primary = Failing(ModelUnavailable("x"))
    model = FallbackModel(primary, second())
    assert model.label == "Primary" and model.capabilities.max_steps == 4
    asyncio.run(model.warm(REQUEST))


def test_a_timeout_on_open_still_falls_back() -> None:
    other = second()
    model = FallbackModel(Failing(ModelTimeout("slow", 30)), other)
    parts, _ = asyncio.run(run(model))
    assert parts == [TextDelta("b")] and model.used is other
