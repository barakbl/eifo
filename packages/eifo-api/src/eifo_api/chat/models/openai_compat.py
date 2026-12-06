"""The OpenAI-compatible adapter: streaming Chat Completions through the ``openai`` SDK.

Used for ``llama-server`` first; OpenAI, Groq, vLLM, OpenRouter and Gemini's
compatible endpoint differ only in ``base_url`` and key.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI

from eifo_api.chat.messages import (
    AssistantText,
    Message,
    Part,
    StopReason,
    TextDelta,
    ToolCall,
    ToolCallArgsDelta,
    ToolCallDone,
    ToolCallStart,
    ToolResult,
    Usage,
    UserText,
)
from eifo_api.chat.models.base import Finish, ModelRequest, ModelStream
from eifo_api.chat.models.errors import (
    ChatModelError,
    ModelOutputError,
    ModelTimeout,
    ModelUnavailable,
)
from eifo_api.chat.profiles import Profile

log = logging.getLogger(__name__)

#: Profile ``extra`` keys the SDK takes as keyword arguments; the rest go in the body.
_SDK_PARAMS = frozenset(
    {
        "reasoning_effort",
        "temperature",
        "top_p",
        "seed",
        "stop",
        "frequency_penalty",
        "presence_penalty",
        "parallel_tool_calls",
        "tool_choice",
        "response_format",
        "user",
    }
)

#: How long the health probe waits for the runtime to answer.
HEALTH_TIMEOUT_SECONDS = 3.0

#: Local servers ignore the key, but the SDK insists on a non-empty one.
_PLACEHOLDER_KEY = "none"

_STOP: dict[str, StopReason] = {
    "stop": "done",
    "tool_calls": "tools",
    "function_call": "tools",
    "length": "length",
    "content_filter": "refused",
}

_RETRY_NOTE = "Invalid JSON arguments for {name}; resend the call with valid JSON."
_NOT_RUN_NOTE = "Not run because another call in the same step was invalid; resend it."


class ThinkStripper:
    """Removes ``<think>...</think>`` from streamed text, whatever the chunk splits.

    Some models print their reasoning as plain text even with thinking off.
    ``feed`` returns what is safe to show so far; ``flush`` returns the rest
    once the stream ends (an unclosed ``<think>`` is dropped).
    """

    OPEN = "<think>"
    CLOSE = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._inside = False
        self._shown = False  # has any visible text been returned yet
        self._trim = False  # drop blank space right after a leading think block

    def feed(self, text: str) -> str:
        self._buf += text
        out: list[str] = []
        while True:
            if self._inside:
                i = self._buf.find(self.CLOSE)
                if i < 0:
                    keep = _partial_suffix(self._buf, self.CLOSE)
                    self._buf = self._buf[len(self._buf) - keep :]
                    break
                self._buf = self._buf[i + len(self.CLOSE) :]
                self._inside = False
                self._trim = not self._shown
            else:
                i = self._buf.find(self.OPEN)
                if i < 0:
                    keep = _partial_suffix(self._buf, self.OPEN)
                    out.append(self._take(len(self._buf) - keep))
                    break
                out.append(self._take(i))
                self._buf = self._buf[len(self.OPEN) :]
                self._inside = True
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self._inside else self._take(len(self._buf))
        self._buf = ""
        self._inside = False
        return rest

    def _take(self, n: int) -> str:
        chunk, self._buf = self._buf[:n], self._buf[n:]
        if self._trim:
            chunk = chunk.lstrip()
            if chunk or self._buf:
                self._trim = False
        if chunk:
            self._shown = True
        return chunk


def _partial_suffix(text: str, tag: str) -> int:
    """Length of the longest proper prefix of ``tag`` that ``text`` ends with."""
    for n in range(min(len(tag) - 1, len(text)), 0, -1):
        if text.endswith(tag[:n]):
            return n
    return 0


@dataclass(slots=True)
class _Call:
    id: str = ""
    name: str = ""
    deltas: list[str] = field(default_factory=list)

    @property
    def raw(self) -> str:
        return "".join(self.deltas)

    def parse(self) -> dict[str, Any] | None:
        """The arguments as an object, or None if they are not complete valid JSON."""
        if not self.name:
            return None
        raw = self.raw.strip()
        if not raw:
            return {}
        try:
            value = json.loads(raw)
        except ValueError:
            return None
        return value if isinstance(value, dict) else None


@dataclass(slots=True)
class _Attempt:
    """What one wire stream produced, besides the text already yielded."""

    calls: dict[int, _Call] = field(default_factory=dict)
    usage: Usage = field(default_factory=Usage)
    finish_reason: str | None = None

    def ordered(self) -> list[_Call]:
        return [self.calls[i] for i in sorted(self.calls)]


def _wire_messages(request: ModelRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if request.system:
        out.append({"role": "system", "content": request.system})
    for message in request.messages:
        out.extend(_wire_message(message, out))
    return out


def _wire_message(message: Message, so_far: list[dict[str, Any]]) -> list[dict[str, Any]]:
    match message:
        case UserText(text):
            return [{"role": "user", "content": text}]
        case AssistantText(text):
            return [{"role": "assistant", "content": text}]
        case ToolCall(id=call_id, name=name, args=args):
            call = {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            last = so_far[-1] if so_far else None
            if last is not None and last["role"] == "assistant" and "tool_calls" in last:
                last["tool_calls"].append(call)  # consecutive calls share one message
                return []
            return [{"role": "assistant", "content": None, "tool_calls": [call]}]
        case ToolResult(call_id=call_id, content=content):
            return [{"role": "tool", "tool_call_id": call_id, "content": content}]
    raise TypeError(f"unknown message {message!r}")  # pragma: no cover


def _wire_tools(request: ModelRequest) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
        }
        for t in request.tools
    ]


def _split_extra(extra: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    params = {k: v for k, v in extra.items() if k in _SDK_PARAMS}
    body = {k: v for k, v in extra.items() if k not in _SDK_PARAMS}
    return params, body


def map_error(exc: Exception, timeout_seconds: float | None = None) -> ChatModelError:
    """Turn an SDK or transport failure into the typed error the loop understands."""
    if isinstance(exc, ChatModelError):
        return exc
    if isinstance(exc, openai.APITimeoutError | httpx.TimeoutException):
        return ModelTimeout(f"chat model timed out: {type(exc).__name__}", timeout_seconds)
    if isinstance(exc, openai.APIConnectionError):
        return ModelUnavailable(f"chat model unreachable: {type(exc).__name__}: {exc}")
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code >= 500:
            return ModelUnavailable(f"chat model failed with HTTP {exc.status_code}")
        return ChatModelError(f"chat model rejected the request (HTTP {exc.status_code})")
    if isinstance(exc, httpx.TransportError):
        return ModelUnavailable(f"chat model unreachable: {type(exc).__name__}: {exc}")
    return ChatModelError(f"chat model failed: {type(exc).__name__}: {exc}")


def _usage(chunk: Any) -> Usage | None:
    usage = getattr(chunk, "usage", None)
    if usage is None:
        return None
    prompt = usage.prompt_tokens or 0
    details = getattr(usage, "prompt_tokens_details", None)
    cached = (getattr(details, "cached_tokens", None) or 0) if details is not None else 0
    if not cached:
        timings = getattr(chunk, "timings", None)
        if isinstance(timings, dict):
            cached = int(timings.get("cache_n") or 0)
    cached = min(cached, prompt)
    return Usage(input=prompt - cached, cached_read=cached, output=usage.completion_tokens or 0)


def _add(a: Usage, b: Usage) -> Usage:
    return Usage(
        input=a.input + b.input,
        cached_read=a.cached_read + b.cached_read,
        cache_write=a.cache_write + b.cache_write,
        output=a.output + b.output,
    )


class OpenAICompatModel:
    """A ``ChatModel`` for any server that speaks Chat Completions."""

    def __init__(
        self,
        profile: Profile,
        *,
        timeout_seconds: float = 30.0,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self.label = profile.label
        self.capabilities = profile.capabilities
        self._model = profile.model
        self._timeout = timeout_seconds
        self._extra = dict(profile.extra)
        if client is None and not profile.base_url.strip():
            # The SDK would fall back to api.openai.com.
            raise ValueError(f"chat profile {profile.key!r} has no base_url")
        # One long-lived client per process: the registry builds one model per profile.
        self._client = client or AsyncOpenAI(
            base_url=profile.base_url,
            api_key=profile.api_key or _PLACEHOLDER_KEY,
            timeout=httpx.Timeout(timeout_seconds),
            max_retries=0,
        )

    def _kwargs(self, request: ModelRequest, messages: list[dict[str, Any]]) -> dict[str, Any]:
        params, body = _split_extra({**self._extra, **request.extra})
        kwargs: dict[str, Any] = {"model": self._model, "messages": messages, **params}
        tools = _wire_tools(request)
        if tools:
            kwargs["tools"] = tools
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens
        if body:
            kwargs["extra_body"] = body
        return kwargs

    async def _open(self, kwargs: dict[str, Any]) -> AsyncIterator[Any]:
        try:
            stream: AsyncIterator[Any] = await self._client.chat.completions.create(
                **kwargs, stream=True, stream_options={"include_usage": True}
            )
        except Exception as exc:
            raise map_error(exc, self._timeout) from exc
        return stream

    async def stream(self, request: ModelRequest) -> ModelStream:
        messages = _wire_messages(request)
        kwargs = self._kwargs(request, messages)
        first = await self._open(kwargs)
        return ModelStream(self._run(kwargs, first))

    async def _run(
        self, kwargs: dict[str, Any], first: AsyncIterator[Any]
    ) -> AsyncIterator[Part | Finish]:
        strip = ThinkStripper()
        attempt = _Attempt()
        usage = Usage()
        # With tools on offer the first attempt may turn out malformed and be retried, so its
        # text is held until it is known good; otherwise a retry would repeat it on screen.
        hold = bool(kwargs.get("tools"))
        held: list[Part] = []
        async for part in self._consume(first, attempt, strip):
            if hold:
                held.append(part)
            else:
                yield part
        usage = _add(usage, attempt.usage)
        calls = attempt.ordered()
        if not any(c.parse() is None for c in calls):
            for part in held:
                yield part
        else:
            retry = dict(kwargs)
            retry["messages"] = [*kwargs["messages"], *_correction(calls)]
            attempt = _Attempt()
            strip = ThinkStripper()
            async for part in self._consume(await self._open(retry), attempt, strip):
                yield part
            usage = _add(usage, attempt.usage)
            calls = attempt.ordered()
            bad = [c.name or "?" for c in calls if c.parse() is None]
            if bad:
                raise ModelOutputError(f"malformed tool call arguments for {', '.join(bad)}")
        for call in calls:
            args = call.parse()
            assert args is not None
            yield ToolCallStart(call.id, call.name)
            for delta in call.deltas:
                yield ToolCallArgsDelta(call.id, delta)
            yield ToolCallDone(call.id, call.name, args)
        stop: StopReason = _STOP.get(attempt.finish_reason or "stop", "done")
        if calls:
            stop = "tools"
        yield Finish(usage, stop)

    async def _consume(
        self, source: AsyncIterator[Any], attempt: _Attempt, strip: ThinkStripper
    ) -> AsyncIterator[Part]:
        """Yield the text of one wire stream; tool calls are held in ``attempt``."""
        try:
            async for chunk in source:
                u = _usage(chunk)
                if u is not None:
                    attempt.usage = u
                for choice in chunk.choices or []:
                    delta = choice.delta
                    if delta is not None and delta.content:
                        text = strip.feed(delta.content)
                        if text:
                            yield TextDelta(text)
                    for tc in (delta.tool_calls or []) if delta is not None else []:
                        call = attempt.calls.setdefault(tc.index, _Call())
                        if tc.id and not call.id:
                            call.id = tc.id
                        fn = tc.function
                        if fn is not None:
                            if fn.name and not call.name:
                                call.name = fn.name
                            if fn.arguments:
                                call.deltas.append(fn.arguments)
                    if choice.finish_reason:
                        attempt.finish_reason = choice.finish_reason
        except Exception as exc:
            raise map_error(exc, self._timeout) from exc
        finally:
            aclose = getattr(source, "aclose", None)
            if aclose is not None:
                await aclose()
        tail = strip.flush()
        if tail:
            yield TextDelta(tail)
        for index, call in attempt.calls.items():
            if not call.id:
                call.id = f"call_{index}"

    async def healthy(self) -> bool:
        """Whether the runtime answers at all (its model list), within a few seconds."""
        try:
            await asyncio.wait_for(self._client.models.list(), timeout=HEALTH_TIMEOUT_SECONDS)
        except Exception as exc:
            log.info("chat runtime is not healthy: %s", map_error(exc))
            return False
        return True

    async def warm(self, prefix: ModelRequest) -> None:
        """Send the fixed prefix with ``max_tokens=1`` so the runtime caches it."""
        kwargs = self._kwargs(prefix, _wire_messages(prefix))
        kwargs["max_tokens"] = 1
        try:
            await self._client.chat.completions.create(**kwargs, stream=False)
        except Exception as exc:  # best effort: a cold cache only costs the first turn
            log.warning("chat model warm-up failed: %s", map_error(exc))


def _correction(calls: list[_Call]) -> list[dict[str, Any]]:
    """The failed attempt and the error that sends it back to the model."""
    wire_calls = [
        {
            "id": c.id,
            "type": "function",
            "function": {
                "name": c.name or "unknown",
                "arguments": "{}" if c.parse() is None else c.raw.strip() or "{}",
            },
        }
        for c in calls
    ]
    messages: list[dict[str, Any]] = [
        {"role": "assistant", "content": None, "tool_calls": wire_calls}
    ]
    for c in calls:
        note = _RETRY_NOTE.format(name=c.name or "the tool") if c.parse() is None else _NOT_RUN_NOTE
        messages.append({"role": "tool", "tool_call_id": c.id, "content": note})
    return messages
