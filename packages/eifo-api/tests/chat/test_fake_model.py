from __future__ import annotations

import asyncio

import pytest

from eifo_api.chat import ModelRequest, TextDelta, Usage, UserText
from eifo_api.chat.models.fake import FakeChatModel, Turn

REQ = ModelRequest(system="s", messages=(UserText("hi"),))


def test_replays_turns_in_order_and_records_requests() -> None:
    model = FakeChatModel(
        [Turn((TextDelta("a"),), Usage(output=1)), Turn((TextDelta("b"),), stop="length")]
    )

    async def go() -> list[str]:
        out = []
        for _ in range(2):
            stream = await model.stream(REQ)
            out.append("".join([p.text async for p in stream if isinstance(p, TextDelta)]))
        return out

    assert asyncio.run(go()) == ["a", "b"]
    assert model.requests == [REQ, REQ]


def test_exhausted_script_fails_loudly() -> None:
    with pytest.raises(AssertionError):
        asyncio.run(FakeChatModel([]).stream(REQ))


def test_warm_is_counted() -> None:
    model = FakeChatModel([])
    asyncio.run(model.warm(REQ))
    assert model.warmed == [REQ]
