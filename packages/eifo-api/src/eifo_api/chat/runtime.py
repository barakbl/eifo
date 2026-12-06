"""The process-wide pieces a turn runs on: the model, the tools, the token minter.

Held on ``app.state`` so the model client and the tool bridge are built once.
Tests replace ``model_factory`` and ``tools`` with fakes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

from fastapi import FastAPI

from eifo_api.chat.bridge import ToolResult as BridgeToolResult
from eifo_api.chat.bridge import get_chat_tools
from eifo_api.chat.models.base import ChatModel, ModelRequest, ToolSpec
from eifo_api.chat.models.registry import build_model
from eifo_api.chat.profiles import Profile
from eifo_api.chat.queue import TurnQueue
from eifo_api.chat.tokens import ChatTokenMinter

logger = logging.getLogger("eifo.api.chat")

#: How long an answer to "is the runtime up?" is reused.
HEALTH_TTL_SECONDS = 5.0
#: The wait between warm-up attempts grows to this.
WARM_MAX_BACKOFF_SECONDS = 30.0


class Toolbox(Protocol):
    """What the turn loop needs from the tools: :class:`~eifo_api.chat.bridge.ChatTools`."""

    async def prefix(self) -> str: ...

    async def specs(self) -> tuple[ToolSpec, ...]: ...

    async def call(
        self, token: str, name: str, arguments: dict[str, Any], page: int = 1
    ) -> BridgeToolResult: ...


class ChatRuntime:
    """Builds and keeps the model per profile, the tools and the token minter."""

    def __init__(
        self,
        app: FastAPI,
        *,
        model_factory: Callable[[Profile], ChatModel] = build_model,
        tools: Toolbox | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._app = app
        self._model_factory = model_factory
        self._tools = tools
        self._models: dict[str, ChatModel] = {}
        self._clock = clock
        self._health: dict[str, tuple[float, bool]] = {}
        self.minter = ChatTokenMinter(app.state.session_factory)
        chat = app.state.settings.chat
        #: One model turn at a time, a few waiting; see :mod:`eifo_api.chat.queue`.
        self.queue = TurnQueue(chat.local_concurrency, chat.queue_size)

    @property
    def tools(self) -> Toolbox:
        if self._tools is None:
            self._tools = get_chat_tools(self._app)
        return self._tools

    def model_for(self, profile: Profile) -> ChatModel:
        model = self._models.get(profile.key)
        if model is None:
            model = self._model_factory(profile)
            self._models[profile.key] = model
        return model

    async def available(self, profile: Profile) -> bool:
        """Whether the model runtime answers; remembered for a few seconds."""
        now = self._clock()
        held = self._health.get(profile.key)
        if held is not None and now - held[0] < HEALTH_TTL_SECONDS:
            return held[1]
        if not profile.configured:
            self._health[profile.key] = (now, False)
            return False
        try:
            model = self.model_for(profile)
        except Exception:
            logger.exception("chat model for profile %s cannot be built", profile.key)
            ok = False
        else:
            ok = await _probe(model)
        self._health[profile.key] = (now, ok)
        return ok

    async def warm_up(
        self, profile: Profile, *, sleep: Callable[[float], Any] = asyncio.sleep
    ) -> None:
        """Prime the runtime with the fixed prefix once it is healthy.

        Retries with a growing wait until it answers, logging each try, so no
        member pays the cold read of the prefix. Never raises; stops when cancelled.
        """
        attempt = 0
        while True:
            try:
                model = self.model_for(profile)
                if await _probe(model):
                    prefix = await self.tools.prefix()
                    specs = await self.tools.specs()
                    await model.warm(ModelRequest(system=prefix, messages=(), tools=specs))
                    logger.info("chat model %s warmed after %d tries", profile.key, attempt + 1)
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("chat warm-up attempt failed")
            attempt += 1
            wait = min(2.0**attempt, WARM_MAX_BACKOFF_SECONDS)
            logger.info(
                "chat runtime %s not ready; warm-up retry %d in %.0fs", profile.key, attempt, wait
            )
            await sleep(wait)


async def _probe(model: ChatModel) -> bool:
    """A model with a ``healthy()`` probe is asked; any other is taken as up."""
    probe = getattr(model, "healthy", None)
    if probe is None:
        return True
    try:
        return bool(await probe())
    except Exception:
        logger.exception("chat health probe failed")
        return False


def get_runtime(app: FastAPI) -> ChatRuntime:
    """The app's :class:`ChatRuntime`, built on first use."""
    runtime: ChatRuntime | None = getattr(app.state, "chat_runtime", None)
    if runtime is None:
        runtime = ChatRuntime(app)
        app.state.chat_runtime = runtime
    return runtime
