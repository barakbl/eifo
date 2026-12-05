"""A fake ``AsyncAnthropic`` that replays recorded stream events; no network."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, cast

from anthropic import AsyncAnthropic
from anthropic.types import RawMessageStreamEvent
from pydantic import TypeAdapter

from eifo_api.chat.models.anthropic import AnthropicModel
from eifo_api.chat.profiles import Profile, make_profile
from eifo_core.settings import ChatProfile

Script = list[list[dict[str, Any]] | Exception]

_EVENT = TypeAdapter(RawMessageStreamEvent)


async def _replay(events: list[dict[str, Any]]) -> AsyncIterator[Any]:
    for event in events:
        yield _EVENT.validate_python(event)


class FakeMessages:
    """Each ``create`` pops one scripted response: an event list or an exception."""

    def __init__(self, script: Script) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _replay(item)


def profile(**overrides: Any) -> Profile:
    config = ChatProfile(
        adapter="anthropic",
        model="claude-test",
        requires_key=True,
        provider="Anthropic",
        **overrides,
    )
    return make_profile("claude", config, {"EIFO_CHAT__KEYS__CLAUDE": "sk-test"})


def anthropic_model_with(script: Script, **overrides: Any) -> tuple[AnthropicModel, FakeMessages]:
    messages = FakeMessages(script)
    client = cast(AsyncAnthropic, SimpleNamespace(messages=messages))
    return AnthropicModel(profile(**overrides), client=client), messages


async def replay(events: list[dict[str, Any]]) -> AsyncIterator[Any]:
    """Validate and yield ``events`` like the SDK's stream does."""
    async for event in _replay(events):
        yield event
