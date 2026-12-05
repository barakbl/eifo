"""The place other models plug in: ``ChatModel`` and the stream it returns."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Protocol, runtime_checkable

from eifo_api.chat.messages import Message, Part, StopReason, Usage
from eifo_core.settings import ChatCapabilities


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool the model may call, with a JSON-schema for its arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ModelRequest:
    system: str
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()
    max_output_tokens: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Finish:
    """The last item an adapter's part generator yields: how the stream ended."""

    usage: Usage
    stop: StopReason


class ModelStream:
    """Parts as they arrive; once exhausted, ``usage`` and ``stop`` are set.

    Adapters write an async generator that yields parts and ends with one
    ``Finish``; this wraps it so the loop never sees the ``Finish`` as a part.
    """

    def __init__(self, source: AsyncIterator[Part | Finish]) -> None:
        self._source = source
        self._finish: Finish | None = None

    def __aiter__(self) -> ModelStream:
        return self

    async def __anext__(self) -> Part:
        if self._finish is not None:
            raise StopAsyncIteration
        item = await self._source.__anext__()
        if isinstance(item, Finish):
            self._finish = item
            await self.aclose()
            raise StopAsyncIteration
        return item

    @property
    def usage(self) -> Usage:
        if self._finish is None:
            raise RuntimeError("usage is only known once the stream is exhausted")
        return self._finish.usage

    @property
    def stop(self) -> StopReason:
        if self._finish is None:
            raise RuntimeError("stop is only known once the stream is exhausted")
        return self._finish.stop

    async def aclose(self) -> None:
        """Release the underlying generator; safe to call more than once."""
        aclose = getattr(self._source, "aclose", None)
        if aclose is not None:
            await aclose()

    async def __aenter__(self) -> ModelStream:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()


@runtime_checkable
class ChatModel(Protocol):
    """What the turn loop talks to. It never asks which vendor is behind it."""

    label: str
    capabilities: ChatCapabilities

    async def stream(self, request: ModelRequest) -> ModelStream:
        """Start one model step."""
        ...

    async def warm(self, prefix: ModelRequest) -> None:
        """Prime a runtime that caches a prefix; a no-op elsewhere."""
        ...
