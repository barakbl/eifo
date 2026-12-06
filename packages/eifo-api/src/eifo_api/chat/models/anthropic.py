"""The Anthropic adapter: streaming Messages through the official ``anthropic`` SDK.

A hosted, paid model. The fixed prefix (system prompt and tools) carries
``cache_control`` so repeat steps read it from the cache; effort is ``low``
(turns are short lookups); tool input streams eagerly; a ``refusal`` stop is
``refused``; thinking blocks are passed back by type, untouched.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import anthropic
import httpx
from anthropic import AsyncAnthropic

from eifo_api.chat.messages import (
    AssistantText,
    Message,
    Part,
    StopReason,
    TextDelta,
    ThinkingPart,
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

#: The Messages API insists on a ceiling; chat answers are short.
DEFAULT_MAX_OUTPUT_TOKENS = 2048
DEFAULT_EFFORT = "low"
_CACHE = {"type": "ephemeral"}

_STOP: dict[str, StopReason] = {
    "end_turn": "done",
    "stop_sequence": "done",
    "pause_turn": "done",
    "tool_use": "tools",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "refusal": "refused",
}

_THINKING_TYPES = frozenset({"thinking", "redacted_thinking"})


def map_error(exc: Exception, timeout_seconds: float | None = None) -> ChatModelError:
    """Turn an SDK or transport failure into the typed error the loop understands."""
    if isinstance(exc, ChatModelError):
        return exc
    if isinstance(exc, anthropic.APITimeoutError | httpx.TimeoutException):
        return ModelTimeout(f"chat model timed out: {type(exc).__name__}", timeout_seconds)
    if isinstance(exc, anthropic.APIConnectionError):
        return ModelUnavailable(f"chat model unreachable: {type(exc).__name__}: {exc}")
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500 or exc.status_code in (408, 429, 529):
            return ModelUnavailable(f"chat model failed with HTTP {exc.status_code}")
        return ChatModelError(f"chat model rejected the request (HTTP {exc.status_code})")
    if isinstance(exc, httpx.TransportError):
        return ModelUnavailable(f"chat model unreachable: {type(exc).__name__}: {exc}")
    return ChatModelError(f"chat model failed: {type(exc).__name__}: {exc}")


def _wire_messages(messages: tuple[Message, ...]) -> list[dict[str, Any]]:
    """Alternating user/assistant turns; neighbours of one role share a message."""
    out: list[dict[str, Any]] = []

    def add(role: str, block: dict[str, Any]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].append(block)
        else:
            out.append({"role": role, "content": [block]})

    for message in messages:
        match message:
            case UserText(text):
                add("user", {"type": "text", "text": text})
            case AssistantText(text):
                add("assistant", {"type": "text", "text": text})
            case ThinkingPart(block):
                add("assistant", dict(block))
            case ToolCall(id=call_id, name=name, args=args):
                add("assistant", {"type": "tool_use", "id": call_id, "name": name, "input": args})
            case ToolResult(call_id=call_id, content=content, is_error=is_error):
                block = {"type": "tool_result", "tool_use_id": call_id, "content": content}
                if is_error:
                    block["is_error"] = True
                add("user", block)
    return out


def _wire_tools(request: ModelRequest) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
            "eager_input_streaming": True,
        }
        for t in request.tools
    ]
    if tools:
        tools[-1]["cache_control"] = dict(_CACHE)  # caches every tool before it too
    return tools


class AnthropicModel:
    """A ``ChatModel`` for Claude."""

    def __init__(
        self,
        profile: Profile,
        *,
        timeout_seconds: float = 30.0,
        client: AsyncAnthropic | None = None,
    ) -> None:
        self.label = profile.label
        self.capabilities = profile.capabilities
        self._model = profile.model
        self._timeout = timeout_seconds
        self._extra = dict(profile.extra)
        self._client = client or AsyncAnthropic(
            api_key=profile.api_key,
            base_url=profile.base_url or None,
            timeout=timeout_seconds,
            max_retries=0,
        )

    def _kwargs(self, request: ModelRequest) -> dict[str, Any]:
        effort = self._extra.get("effort", DEFAULT_EFFORT)
        kwargs: dict[str, Any] = {
            "model": self._model,
            "max_tokens": request.max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS,
            "messages": _wire_messages(request.messages),
            "output_config": {"effort": effort},
        }
        if request.system:
            kwargs["system"] = [
                {"type": "text", "text": request.system, "cache_control": dict(_CACHE)}
            ]
        tools = _wire_tools(request)
        if tools:
            kwargs["tools"] = tools
        # Only an opaque, salted id may go to the provider; never the member's own.
        user_id = request.extra.get("user_id")
        if isinstance(user_id, str) and user_id:
            kwargs["metadata"] = {"user_id": user_id}
        return kwargs

    async def stream(self, request: ModelRequest) -> ModelStream:
        kwargs = self._kwargs(request)
        try:
            events: AsyncIterator[Any] = await self._client.messages.create(**kwargs, stream=True)
        except Exception as exc:
            raise map_error(exc, self._timeout) from exc
        return ModelStream(self._run(events))

    async def warm(self, prefix: ModelRequest) -> None:
        """A hosted prefix cache fills on first use; nothing to prime."""

    async def _run(self, events: AsyncIterator[Any]) -> AsyncIterator[Part | Finish]:
        blocks: dict[int, dict[str, Any]] = {}
        usage = Usage()
        stop: StopReason = "done"
        try:
            async for event in events:
                kind = event.type
                if kind == "message_start":
                    usage = _usage(event.message.usage, usage)
                elif kind == "message_delta":
                    usage = _usage(event.usage, usage)
                    reason = event.delta.stop_reason
                    if reason is not None:
                        stop = _STOP.get(reason, "done")
                elif kind == "content_block_start":
                    block = event.content_block
                    state = _start_block(block)
                    blocks[event.index] = state
                    if state["type"] == "tool_use":
                        yield ToolCallStart(state["id"], state["name"])
                elif kind == "content_block_delta":
                    part = _delta(blocks[event.index], event.delta)
                    if part is not None:
                        yield part
                elif kind == "content_block_stop":
                    done = _stop_block(blocks.pop(event.index, None))
                    if done is not None:
                        yield done
        except ChatModelError:
            raise
        except Exception as exc:
            raise map_error(exc, self._timeout) from exc
        yield Finish(usage, stop)


def _usage(raw: Any, before: Usage) -> Usage:
    """Fold a usage report into the running one; later reports hold cumulative counts."""

    def pick(name: str, old: int) -> int:
        value = getattr(raw, name, None)
        return value if isinstance(value, int) else old

    return Usage(
        input=pick("input_tokens", before.input),
        cached_read=pick("cache_read_input_tokens", before.cached_read),
        cache_write=pick("cache_creation_input_tokens", before.cache_write),
        output=pick("output_tokens", before.output),
    )


def _start_block(block: Any) -> dict[str, Any]:
    if block.type == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name, "json": []}
    if block.type == "redacted_thinking":
        return {"type": "redacted_thinking", "data": block.data}
    if block.type == "thinking":
        return {"type": "thinking", "thinking": block.thinking or "", "signature": ""}
    return {"type": block.type}


def _delta(state: dict[str, Any], delta: Any) -> Part | None:
    kind = delta.type
    if kind == "text_delta":
        return TextDelta(delta.text) if delta.text else None
    if kind == "input_json_delta":
        state["json"].append(delta.partial_json)
        return ToolCallArgsDelta(state["id"], delta.partial_json) if delta.partial_json else None
    if kind == "thinking_delta":
        state["thinking"] += delta.thinking
    elif kind == "signature_delta":
        state["signature"] = delta.signature
    return None


def _stop_block(state: dict[str, Any] | None) -> Part | None:
    if state is None:
        return None
    if state["type"] == "tool_use":
        raw = "".join(state["json"]).strip()
        try:
            args = json.loads(raw) if raw else {}
        except ValueError as exc:
            raise ModelOutputError(f"invalid JSON arguments for {state['name']}") from exc
        if not isinstance(args, dict):
            raise ModelOutputError(f"arguments for {state['name']} are not an object")
        return ToolCallDone(state["id"], state["name"], args)
    if state["type"] in _THINKING_TYPES:
        return ThinkingPart({k: v for k, v in state.items()})
    return None
