"""What is specific to the Anthropic adapter; the shared behaviour is in the contract test."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import anthropic
import httpx
import pytest
from anthropic_fakes import anthropic_model_with

from eifo_api.chat import (
    ChatModelError,
    ModelRequest,
    ModelTimeout,
    ModelUnavailable,
    ThinkingPart,
    ToolCall,
    ToolCallArgsDelta,
    ToolCallDone,
    ToolResult,
    ToolSpec,
    UserText,
)
from eifo_api.chat.messages import AssistantText, Part
from eifo_api.chat.models.anthropic import map_error
from eifo_api.chat.models.errors import ModelOutputError

START: dict[str, Any] = {
    "type": "message_start",
    "message": {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": "m",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 1},
    },
}
END: list[dict[str, Any]] = [
    {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
        "usage": {"output_tokens": 2},
    },
    {"type": "message_stop"},
]


def block(index: int, content_block: dict[str, Any]) -> dict[str, Any]:
    return {"type": "content_block_start", "index": index, "content_block": content_block}


def delta(index: int, d: dict[str, Any]) -> dict[str, Any]:
    return {"type": "content_block_delta", "index": index, "delta": d}


def stop(index: int) -> dict[str, Any]:
    return {"type": "content_block_stop", "index": index}


def tool_block(index: int = 0) -> dict[str, Any]:
    return block(index, {"type": "tool_use", "id": "t1", "name": "search", "input": {}})


TOOL = ToolSpec("search", "find titles", {"type": "object", "properties": {}})
REQUEST = ModelRequest(system="sys", messages=(UserText("hi"),), tools=(TOOL,))


async def collect(model: Any, request: ModelRequest = REQUEST) -> list[Part]:
    stream = await model.stream(request)
    return [p async for p in stream]


def test_request_has_cache_control_effort_and_eager_tools() -> None:
    model, fake = anthropic_model_with([[START, *END]])
    asyncio.run(collect(model))
    call = fake.calls[0]
    assert call["stream"] is True
    assert call["system"] == [
        {"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}
    ]
    assert call["output_config"] == {"effort": "low"}
    assert call["tools"][0]["eager_input_streaming"] is True
    assert call["tools"][0]["cache_control"] == {"type": "ephemeral"}
    assert call["model"] == "claude-test"


def test_effort_can_be_raised_in_the_profile() -> None:
    model, fake = anthropic_model_with([[START, *END]], extra={"effort": "medium"})
    asyncio.run(collect(model))
    assert fake.calls[0]["output_config"] == {"effort": "medium"}


def test_only_an_opaque_id_is_ever_sent() -> None:
    model, fake = anthropic_model_with([[START, *END], [START, *END]])
    asyncio.run(collect(model))
    assert "metadata" not in fake.calls[0]
    hashed = ModelRequest("s", (UserText("hi"),), extra={"user_id": "abc123"})
    asyncio.run(collect(model, hashed))
    assert fake.calls[1]["metadata"] == {"user_id": "abc123"}


def test_refusal_is_refused() -> None:
    refusal = {
        "type": "message_delta",
        "delta": {"stop_reason": "refusal", "stop_sequence": None},
        "usage": {"output_tokens": 0},
    }
    model, _ = anthropic_model_with([[START, refusal]])

    async def go() -> str:
        stream = await model.stream(REQUEST)
        _ = [p async for p in stream]
        return stream.stop

    assert asyncio.run(go()) == "refused"


def test_thinking_block_comes_out_whole_and_goes_back_by_type() -> None:
    events = [
        START,
        block(0, {"type": "thinking", "thinking": "", "signature": ""}),
        delta(0, {"type": "thinking_delta", "thinking": "hmm"}),
        delta(0, {"type": "signature_delta", "signature": "sig"}),
        stop(0),
        block(1, {"type": "redacted_thinking", "data": "xyz"}),
        stop(1),
        *END,
    ]
    model, fake = anthropic_model_with([events, [START, *END]])
    thinking = [p for p in asyncio.run(collect(model)) if isinstance(p, ThinkingPart)]
    assert thinking[0].block == {"type": "thinking", "thinking": "hmm", "signature": "sig"}
    assert thinking[1].block == {"type": "redacted_thinking", "data": "xyz"}

    history = (
        UserText("hi"),
        thinking[0],
        ToolCall("c1", "search", {"q": "x"}),
        ToolResult("c1", "ok"),
        ToolResult("c2", "bad", is_error=True),
        AssistantText("done"),
    )
    asyncio.run(collect(model, ModelRequest("s", history)))
    wire = fake.calls[1]["messages"]
    assert [m["role"] for m in wire] == ["user", "assistant", "user", "assistant"]
    assert [b["type"] for b in wire[1]["content"]] == ["thinking", "tool_use"]
    assert wire[1]["content"][0]["signature"] == "sig"
    assert wire[2]["content"][1]["is_error"] is True


def test_tool_call_streams_args_and_ends_with_the_parsed_call() -> None:
    events = [
        START,
        tool_block(),
        delta(0, {"type": "input_json_delta", "partial_json": '{"q": '}),
        delta(0, {"type": "input_json_delta", "partial_json": '"x"}'}),
        stop(0),
        *END,
    ]
    model, _ = anthropic_model_with([events])
    parts = asyncio.run(collect(model))
    assert [type(p) for p in parts][1:3] == [ToolCallArgsDelta, ToolCallArgsDelta]
    assert parts[-1] == ToolCallDone("t1", "search", {"q": "x"})


def test_a_tool_call_with_no_arguments_is_an_empty_object() -> None:
    model, _ = anthropic_model_with([[START, tool_block(), stop(0)]])
    assert asyncio.run(collect(model))[-1] == ToolCallDone("t1", "search", {})


@pytest.mark.parametrize("raw", ['{"q": ', "[1]"])
def test_bad_tool_arguments_are_an_output_error(raw: str) -> None:
    events = [START, tool_block(), delta(0, {"type": "input_json_delta", "partial_json": raw})]
    model, _ = anthropic_model_with([[*events, stop(0)]])
    with pytest.raises(ModelOutputError):
        asyncio.run(collect(model))


def test_usage_counts_cache_and_final_output() -> None:
    usage = {
        "input_tokens": 5,
        "cache_read_input_tokens": 7,
        "cache_creation_input_tokens": 3,
        "output_tokens": 1,
    }
    start = {**START, "message": {**START["message"], "usage": usage}}
    empty = delta(0, {"type": "text_delta", "text": ""})
    events = [start, block(0, {"type": "text", "text": ""}), empty, stop(0), *END]
    model, _ = anthropic_model_with([events])

    async def go() -> tuple[list[Part], Any]:
        stream = await model.stream(REQUEST)
        parts = [p async for p in stream]
        return parts, stream.usage

    parts, got = asyncio.run(go())
    assert parts == []  # empty text is not a part
    assert (got.input, got.cached_read, got.cache_write, got.output) == (5, 7, 3, 2)


def _status(code: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return anthropic.APIStatusError("x", response=httpx.Response(code, request=request), body=None)


def test_errors_are_typed() -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    assert isinstance(map_error(anthropic.APIConnectionError(request=request)), ModelUnavailable)
    timed_out = map_error(anthropic.APITimeoutError(request=request))
    assert isinstance(timed_out, ModelTimeout)
    assert isinstance(map_error(httpx.ReadTimeout("x")), ModelTimeout)
    assert not isinstance(map_error(anthropic.APIConnectionError(request=request)), ModelTimeout)
    for code in (500, 429, 529):
        assert isinstance(map_error(_status(code)), ModelUnavailable)
    assert type(map_error(_status(400))) is ChatModelError
    assert isinstance(map_error(httpx.ReadError("x")), ModelUnavailable)
    assert type(map_error(ValueError("x"))) is ChatModelError
    already = ModelOutputError("x")
    assert map_error(already) is already


def test_a_failure_opening_the_stream_is_mapped() -> None:
    model, _ = anthropic_model_with([_status(503)])
    with pytest.raises(ModelUnavailable):
        asyncio.run(collect(model))


def test_a_failure_mid_stream_is_mapped() -> None:
    model, fake = anthropic_model_with([])

    async def broken(**_: Any) -> AsyncIterator[Any]:
        async def gen() -> AsyncIterator[Any]:
            yield (await anext(_replay_one()))
            raise httpx.ReadError("cut")

        return gen()

    async def _replay_one() -> AsyncIterator[Any]:
        from anthropic_fakes import replay

        async for event in replay([START]):
            yield event

    fake.create = broken  # type: ignore[method-assign]
    with pytest.raises(ModelUnavailable):
        asyncio.run(collect(model))


def test_warm_is_a_noop() -> None:
    model, fake = anthropic_model_with([])
    asyncio.run(model.warm(REQUEST))
    assert fake.calls == []
