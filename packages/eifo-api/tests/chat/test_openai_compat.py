from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import openai
import pytest
import respx
from openai_fakes import fake_client, load, model_with, profile
from pydantic import ValidationError

from eifo_api.chat import (
    AssistantText,
    ChatModelError,
    ModelOutputError,
    ModelRequest,
    ModelTimeout,
    ModelUnavailable,
    TextDelta,
    ToolCall,
    ToolCallArgsDelta,
    ToolCallDone,
    ToolCallStart,
    ToolResult,
    ToolSpec,
    Usage,
    UserText,
)
from eifo_api.chat.models.openai_compat import OpenAICompatModel, ThinkStripper, map_error
from eifo_api.chat.models.registry import build_model
from eifo_core.settings import ChatConfig

REQUEST = ModelRequest(system="sys", messages=(UserText("hi"),))
TOOL = ToolSpec("search_titles", "Search.", {"type": "object", "properties": {}})
WITH_TOOL = ModelRequest("s", (UserText("hi"),), (TOOL,))


async def _run(model: OpenAICompatModel, request: ModelRequest) -> Any:
    stream = await model.stream(request)
    parts = [p async for p in stream]
    return parts, stream.usage, stream.stop


def run(model: OpenAICompatModel, request: ModelRequest = REQUEST) -> Any:
    return asyncio.run(_run(model, request))


# ------------------------------------------------------------- ThinkStripper


def _strip_in_pieces(pieces: list[str]) -> str:
    s = ThinkStripper()
    return "".join(s.feed(p) for p in pieces) + s.flush()


TEXT = "<think>plan a bit</think>\n\nTry Parasite."


@pytest.mark.parametrize("cut", range(len(TEXT) + 1))
def test_strip_split_anywhere(cut: int) -> None:
    assert _strip_in_pieces([TEXT[:cut], TEXT[cut:]]) == "Try Parasite."


def test_strip_one_char_at_a_time() -> None:
    assert _strip_in_pieces(list(TEXT)) == "Try Parasite."


def test_strip_keeps_plain_text_and_lone_angle_brackets() -> None:
    assert _strip_in_pieces(["a < b ", "and <thin", "g> ok"]) == "a < b and <thing> ok"


def test_strip_partial_tag_at_the_end_is_flushed_as_text() -> None:
    assert _strip_in_pieces(["hello <thi"]) == "hello <thi"


def test_strip_unclosed_think_is_dropped() -> None:
    assert _strip_in_pieces(["ok <think>never ", "closed"]) == "ok "


def test_strip_two_blocks_and_text_between() -> None:
    assert _strip_in_pieces(["<think>a</think>x<think>b</think> y"]) == "x y"


# ------------------------------------------------------------- the stream


def test_glm_tool_call_fixture() -> None:
    model, calls = model_with([load("llama_glm_tool_call.jsonl")])
    parts, usage, stop = run(model, WITH_TOOL)
    assert parts[:2] == [TextDelta("Let me "), TextDelta("look.")]
    assert parts[2] == ToolCallStart("call_a1", "search_titles")
    joined = "".join(p.delta for p in parts if isinstance(p, ToolCallArgsDelta))
    assert json.loads(joined) == {"genre": "drama", "year": 2019}
    assert parts[-1] == ToolCallDone("call_a1", "search_titles", {"genre": "drama", "year": 2019})
    assert stop == "tools"
    # llama-server reports the cached prefix in timings.cache_n
    assert usage == Usage(input=20, cached_read=100, output=30)
    assert len(calls.calls) == 1


def test_usage_prefers_prompt_tokens_details() -> None:
    chunks = load("llama_text_think.jsonl")
    chunks[-1]["usage"]["prompt_tokens_details"] = {"cached_tokens": 40}
    _, usage, _ = run(model_with([chunks])[0])
    assert usage == Usage(input=10, cached_read=40, output=20)


def test_think_text_is_stripped_from_the_stream() -> None:
    parts, _, stop = run(model_with([load("llama_text_think.jsonl")])[0])
    assert "".join(p.text for p in parts if isinstance(p, TextDelta)) == "Try Parasite."
    assert stop == "done"


def _tool_chunk(index: int, **fn: Any) -> dict[str, Any]:
    call: dict[str, Any] = {"index": index, "function": fn}
    if "name" in fn:
        call["id"] = f"c{index}"
    return {
        "id": "x",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "m",
        "choices": [{"index": 0, "delta": {"tool_calls": [call]}, "finish_reason": None}],
    }


def test_interleaved_calls_are_joined_per_index() -> None:
    chunks = [
        _tool_chunk(0, name="a", arguments=""),
        _tool_chunk(1, name="b", arguments=""),
        _tool_chunk(0, arguments='{"x":'),
        _tool_chunk(1, arguments='{"y":'),
        _tool_chunk(0, arguments="1}"),
        _tool_chunk(1, arguments="2}"),
    ]
    parts, _, stop = run(model_with([chunks])[0])
    done = [p for p in parts if isinstance(p, ToolCallDone)]
    assert done == [ToolCallDone("c0", "a", {"x": 1}), ToolCallDone("c1", "b", {"y": 2})]
    assert stop == "tools"


def test_call_without_arguments_and_without_id() -> None:
    chunk = _tool_chunk(0, name="ping")
    del chunk["choices"][0]["delta"]["tool_calls"][0]["id"]
    parts, _, _ = run(model_with([[chunk]])[0])
    assert parts == [ToolCallStart("call_0", "ping"), ToolCallDone("call_0", "ping", {})]


@pytest.mark.parametrize(
    ("reason", "want"), [("length", "length"), ("content_filter", "refused"), ("stop", "done")]
)
def test_finish_reasons(reason: str, want: str) -> None:
    chunk = {
        "id": "x",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "m",
        "choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": reason}],
    }
    assert run(model_with([[chunk]])[0])[2] == want


# ------------------------------------------------------------- malformed calls


def test_malformed_call_goes_back_once_and_recovers() -> None:
    model, calls = model_with([load("llama_malformed_call.jsonl"), load("llama_good_retry.jsonl")])
    parts, usage, stop = run(model, WITH_TOOL)
    assert [type(p) for p in parts] == [
        ToolCallStart,
        ToolCallArgsDelta,
        ToolCallArgsDelta,
        ToolCallDone,
    ]
    assert parts[0] == ToolCallStart("call_ok", "search_titles")
    assert stop == "tools"
    assert usage == Usage(input=230, output=22)  # both attempts are summed
    assert len(calls.calls) == 2
    retry = calls.calls[1]["messages"]
    assert retry[-2]["role"] == "assistant" and retry[-2]["tool_calls"][0]["id"] == "call_bad"
    assert retry[-1] == {
        "role": "tool",
        "tool_call_id": "call_bad",
        "content": "Invalid JSON arguments for search_titles; resend the call with valid JSON.",
    }


def test_text_of_a_retried_attempt_is_not_shown_twice() -> None:
    text = {
        "id": "c",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "glm",
        "choices": [{"index": 0, "delta": {"content": "Let me look."}, "finish_reason": None}],
    }
    bad = [text, *load("llama_malformed_call.jsonl")]
    good = [text, *load("llama_good_retry.jsonl")]
    model, _ = model_with([bad, good])
    parts, _, _ = run(model, WITH_TOOL)
    assert [p for p in parts if isinstance(p, TextDelta)] == [TextDelta("Let me look.")]


def test_second_malformed_call_ends_the_step_with_an_error() -> None:
    model, calls = model_with([load("llama_malformed_call.jsonl")] * 2)
    with pytest.raises(ModelOutputError):
        run(model)
    assert len(calls.calls) == 2


def test_arguments_that_are_not_an_object_are_malformed() -> None:
    chunks = [_tool_chunk(0, name="a", arguments="[1, 2]")]
    model, _ = model_with([chunks, chunks])
    with pytest.raises(ModelOutputError):
        run(model)


def test_valid_sibling_of_a_bad_call_is_told_it_did_not_run() -> None:
    bad = [_tool_chunk(0, name="a", arguments="{"), _tool_chunk(1, name="b", arguments="{}")]
    good = [_tool_chunk(0, name="a", arguments="{}")]
    model, calls = model_with([bad, good])
    parts, _, _ = run(model)
    assert [p.name for p in parts if isinstance(p, ToolCallDone)] == ["a"]
    tool_msgs = [m for m in calls.calls[1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 2 and "Not run" in tool_msgs[1]["content"]


# ------------------------------------------------------------- the request


def test_request_translation() -> None:
    request = ModelRequest(
        system="sys",
        messages=(
            UserText("find drama"),
            AssistantText("ok"),
            ToolCall("c1", "search_titles", {"genre": "drama"}),
            ToolCall("c2", "search_titles", {"genre": "comedy"}),
            ToolResult("c1", "[1]"),
            ToolResult("c2", "[2]", is_error=True),
        ),
        tools=(TOOL,),
        max_output_tokens=256,
    )
    model, calls = model_with(
        [[]],
        extra={
            "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_effort": "low",
        },
    )
    run(model, request)
    sent = calls.calls[0]
    assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
    assert sent["model"] == "glm" and sent["max_tokens"] == 256
    assert sent["reasoning_effort"] == "low"
    assert sent["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert sent["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "search_titles",
                "description": "Search.",
                "parameters": TOOL.parameters,
            },
        }
    ]
    roles = [m["role"] for m in sent["messages"]]
    assert roles == ["system", "user", "assistant", "assistant", "tool", "tool"]
    folded = sent["messages"][3]
    assert [c["id"] for c in folded["tool_calls"]] == ["c1", "c2"]
    assert json.loads(folded["tool_calls"][0]["function"]["arguments"]) == {"genre": "drama"}
    assert sent["messages"][4] == {"role": "tool", "tool_call_id": "c1", "content": "[1]"}


def test_request_extra_overrides_profile_extra_and_omits_empty_fields() -> None:
    model, calls = model_with([[]], extra={"reasoning_effort": "low"})
    run(model, ModelRequest("", (UserText("hi"),), extra={"reasoning_effort": "high"}))
    sent = calls.calls[0]
    assert sent["reasoning_effort"] == "high"
    assert "tools" not in sent and "max_tokens" not in sent and "extra_body" not in sent
    assert sent["messages"][0]["role"] == "user"  # an empty system prompt is left out


def test_key_is_optional() -> None:
    model = OpenAICompatModel(profile())
    assert model._client.api_key == "none"
    assert str(model._client.base_url).startswith("http://127.0.0.1:8080/v1")
    assert OpenAICompatModel(profile(api_key="k"))._client.api_key == "k"


def test_one_client_serves_every_step() -> None:
    client, completions = fake_client([[], []])
    model = OpenAICompatModel(profile(), client=client)
    run(model)
    run(model)
    assert len(completions.calls) == 2 and model._client is client


# ------------------------------------------------------------- warm


def test_warm_sends_the_prefix_with_one_token() -> None:
    model, calls = model_with([[]])
    asyncio.run(model.warm(ModelRequest("sys", (UserText("hi"),), (TOOL,), max_output_tokens=99)))
    sent = calls.calls[0]
    assert sent["max_tokens"] == 1 and sent["stream"] is False
    assert sent["tools"] and sent["messages"][0] == {"role": "system", "content": "sys"}


def test_warm_failure_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    request = httpx.Request("POST", "http://x")
    model, _ = model_with([openai.APIConnectionError(request=request)])
    asyncio.run(model.warm(REQUEST))
    assert "warm-up failed" in caplog.text


# ------------------------------------------------------------- errors (real SDK, mocked HTTP)

URL = "http://127.0.0.1:8080/v1/chat/completions"


def _real_model() -> OpenAICompatModel:
    return OpenAICompatModel(profile(), timeout_seconds=1)


@respx.mock
def test_connection_refused_is_unavailable() -> None:
    respx.post(URL).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ModelUnavailable):
        run(_real_model())


@respx.mock
def test_timeout_before_the_first_byte_is_a_timeout() -> None:
    respx.post(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(ModelTimeout) as raised:
        run(_real_model())
    assert raised.value.seconds == 1
    assert isinstance(raised.value, ModelUnavailable)  # a fallback profile is still tried


def test_map_error_separates_timeout_from_refused_and_5xx() -> None:
    request = httpx.Request("POST", URL)
    assert isinstance(map_error(openai.APITimeoutError(request=request)), ModelTimeout)
    assert isinstance(map_error(httpx.ReadTimeout("x")), ModelTimeout)
    refused = map_error(openai.APIConnectionError(request=request))
    assert isinstance(refused, ModelUnavailable)
    assert not isinstance(refused, ModelTimeout)


@respx.mock
@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_is_unavailable(status: int) -> None:
    respx.post(URL).mock(return_value=httpx.Response(status, json={"error": "down"}))
    with pytest.raises(ModelUnavailable):
        run(_real_model())


@respx.mock
def test_4xx_is_a_plain_chat_model_error() -> None:
    respx.post(URL).mock(return_value=httpx.Response(400, json={"error": "bad"}))
    with pytest.raises(ChatModelError) as info:
        run(_real_model())
    assert not isinstance(info.value, ModelUnavailable)


@respx.mock
def test_a_real_sse_stream_parses() -> None:
    chunks = load("llama_glm_tool_call.jsonl")
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200, content=body, headers={"content-type": "text/event-stream"}
        )
    )
    parts, _, stop = run(_real_model(), WITH_TOOL)
    assert stop == "tools" and isinstance(parts[-1], ToolCallDone)
    assert route.calls[0].request.headers["authorization"] == "Bearer none"


def test_a_failure_mid_stream_is_mapped() -> None:
    class Boom:
        def __aiter__(self) -> Boom:
            return self

        async def __anext__(self) -> Any:
            raise httpx.ReadError("cut")

    model, completions = model_with([[]])

    async def create(**_: Any) -> Any:
        return Boom()

    completions.create = create  # type: ignore[method-assign]
    with pytest.raises(ModelUnavailable):
        run(model)


def test_unexpected_exception_is_wrapped() -> None:
    model, _ = model_with([ValueError("odd")])
    with pytest.raises(ChatModelError, match="odd"):
        run(model)


# ------------------------------------------------------------- registry and settings


def test_registry_builds_the_adapter_with_the_configured_timeout() -> None:
    built = build_model(profile())
    assert isinstance(built, OpenAICompatModel)
    assert built._client.timeout == httpx.Timeout(30.0)
    assert built.label == "local"


def test_provider_timeout_must_be_at_least_one_second() -> None:
    assert ChatConfig().provider_timeout_seconds == 30
    with pytest.raises(ValidationError):
        ChatConfig(provider_timeout_seconds=0)


def test_turn_deadline_defaults_to_45_reads_toml_and_must_be_positive() -> None:
    assert ChatConfig().turn_deadline_seconds == 45
    assert ChatConfig.model_validate({"turn_deadline_seconds": 60}).turn_deadline_seconds == 60
    with pytest.raises(ValidationError):
        ChatConfig(turn_deadline_seconds=0)


def test_max_tool_result_chars_defaults_to_unlimited() -> None:
    from eifo_core.settings import ChatCapabilities

    assert ChatCapabilities().max_tool_result_chars == 0
    with pytest.raises(ValidationError):
        ChatCapabilities(max_tool_result_chars=-1)
