"""Try a second model, once, when the first is unavailable."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from eifo_api.chat.messages import Part
from eifo_api.chat.models.base import ChatModel, Finish, ModelRequest, ModelStream
from eifo_api.chat.models.errors import ModelUnavailable
from eifo_core.settings import ChatCapabilities

log = logging.getLogger(__name__)


class FallbackModel:
    """A ``ChatModel`` that falls back to ``secondary`` on ``ModelUnavailable``.

    Only before anything was shown: once a part has been yielded the answer is
    on the member's screen and a second model would repeat or contradict it, so
    the error goes up. ``used`` says which model produced the last stream, for
    the cost and notice code (the fallback is another provider).

    ``used`` is per instance: build one ``FallbackModel`` per turn, and have the
    turn loop (#199) and the notice (#204) read it, show the provider that
    answered, and price the turn with that profile.
    """

    def __init__(self, primary: ChatModel, secondary: ChatModel) -> None:
        self.primary = primary
        self.secondary = secondary
        self.label = primary.label
        self.capabilities: ChatCapabilities = primary.capabilities
        self.used: ChatModel = primary

    async def stream(self, request: ModelRequest) -> ModelStream:
        self.used = self.primary
        try:
            first = await self.primary.stream(request)
        except ModelUnavailable as exc:
            return await self._fall_back(request, exc)
        return ModelStream(self._run(first, request))

    async def _fall_back(self, request: ModelRequest, exc: ModelUnavailable) -> ModelStream:
        log.warning(
            "chat model %s unavailable, trying %s: %s", self.label, self.secondary.label, exc
        )
        self.used = self.secondary
        return await self.secondary.stream(request)

    async def _run(self, first: ModelStream, request: ModelRequest) -> AsyncIterator[Part | Finish]:
        yielded = False
        try:
            async for part in first:
                yielded = True
                yield part
        except ModelUnavailable as exc:
            await first.aclose()
            if yielded:
                raise
            second = await self._fall_back(request, exc)
            async for part in second:
                yield part
            yield Finish(second.usage, second.stop)
            return
        yield Finish(first.usage, first.stop)

    async def warm(self, prefix: ModelRequest) -> None:
        await self.primary.warm(prefix)
