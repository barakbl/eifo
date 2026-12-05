"""Server-sent events: framing, and a keep-alive for a stream that goes quiet.

A turn on the local model can think for ten seconds or more between events. A
proxy that sees nothing for a while closes the connection, so every
``KEEPALIVE_SECONDS`` of silence a comment line goes out; clients ignore it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, ClassVar, Protocol

#: Silence this long is broken by a comment line.
KEEPALIVE_SECONDS = 15.0
#: The comment frame itself.
KEEPALIVE_FRAME = ": keep-alive\n\n"


class Framed(Protocol):
    """An event that knows its name and its JSON body."""

    name: ClassVar[str]

    def data(self) -> dict[str, Any]: ...


def encode(event: Framed) -> str:
    """One SSE frame: ``event:`` and a single-line JSON ``data:``."""
    body = json.dumps(event.data(), ensure_ascii=False, separators=(",", ":"))
    return f"event: {event.name}\ndata: {body}\n\n"


async def with_keepalive[T](
    source: AsyncIterator[T], interval: float = KEEPALIVE_SECONDS
) -> AsyncGenerator[T | None]:
    """Items of ``source``, and ``None`` each time ``interval`` passes with none.

    The wait never cancels the pending item, so a slow step is not lost. When
    this generator is closed or cancelled, so is ``source``: that is what lets a
    client that went away stop the model.
    """
    pending: asyncio.Future[T] | None = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(_advance(source))
            done, _ = await asyncio.wait({pending}, timeout=interval)
            if not done:
                yield None
                continue
            finished, pending = pending, None
            try:
                yield finished.result()
            except _Exhausted:
                return
    finally:
        if pending is not None:
            pending.cancel()
            with contextlib.suppress(asyncio.CancelledError, _Exhausted):
                await pending
        closer = getattr(source, "aclose", None)
        if closer is not None:
            await closer()


class _Exhausted(Exception):  # noqa: N818 - a sentinel, carried through a Future
    pass


async def _advance[T](source: AsyncIterator[T]) -> T:
    try:
        return await source.__anext__()
    except StopAsyncIteration:
        raise _Exhausted from None
