"""A fake ``AsyncOpenAI`` that replays recorded chunks; no network."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionChunk

from eifo_api.chat.models.openai_compat import OpenAICompatModel
from eifo_api.chat.profiles import Profile, make_profile
from eifo_core.settings import ChatProfile

FIXTURES = Path(__file__).parent / "fixtures"

Script = list[list[dict[str, Any]] | Exception]


def load(name: str) -> list[dict[str, Any]]:
    lines = (FIXTURES / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


async def _replay(chunks: list[dict[str, Any]]) -> AsyncIterator[ChatCompletionChunk]:
    for chunk in chunks:
        yield ChatCompletionChunk.model_validate(chunk)


class FakeCompletions:
    """Each ``create`` pops one scripted response: a chunk list or an exception."""

    def __init__(self, script: Script) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _replay(item) if kwargs.get("stream") else SimpleNamespace(choices=[])


def fake_client(script: Script) -> tuple[AsyncOpenAI, FakeCompletions]:
    completions = FakeCompletions(script)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return cast(AsyncOpenAI, client), completions


def profile(api_key: str | None = None, **overrides: Any) -> Profile:
    config = ChatProfile(model="glm", base_url="http://127.0.0.1:8080/v1", **overrides)
    environ = {"EIFO_CHAT__KEYS__LOCAL": api_key} if api_key else {}
    return make_profile("local", config, environ)


def model_with(script: Script, **overrides: Any) -> tuple[OpenAICompatModel, FakeCompletions]:
    client, completions = fake_client(script)
    return OpenAICompatModel(profile(**overrides), client=client), completions
