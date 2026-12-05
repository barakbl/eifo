"""profile_for is the only seam: change it and one member gets another model."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

import pytest

from eifo_api.chat import profiles
from eifo_api.chat.messages import AssistantText, TextDelta, UserText
from eifo_api.chat.models.base import ModelRequest
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.profiles import Profile
from eifo_core.settings import ChatCapabilities, Settings


@dataclass(frozen=True)
class Member:
    id: int


async def run_turn(member: Member) -> tuple[str, int]:
    """A stand-in for the turn loop: it only ever asks ``profile_for``."""
    profile = profiles.profile_for(member)
    model = FakeChatModel([Turn((TextDelta(profile.label),))], capabilities=profile.capabilities)
    stream = await model.stream(ModelRequest("s", (UserText("hi"),)))
    text = "".join([p.text async for p in stream if isinstance(p, TextDelta)])
    steps = model.capabilities.max_steps if model.capabilities.advice else 1
    assert AssistantText(text)
    return text, steps


def test_v1_gives_everyone_the_active_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EIFO_CONFIG_FILE", "config/does-not-exist.toml")
    assert profiles.profile_for(Member(1)).key == "local"
    assert profiles.profile_for(None) == profiles.profile_for(Member(2))
    assert profiles.profile_for(Member(1), Settings()).capabilities.advice is False


def test_changing_only_profile_for_changes_one_member(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EIFO_CONFIG_FILE", "config/does-not-exist.toml")
    default = profiles.profile_for
    assert asyncio.run(run_turn(Member(1))) == ("Local", 1)

    strong: Profile = replace(
        default(),
        key="strong",
        label="Strong",
        capabilities=ChatCapabilities(advice=True, max_steps=4),
    )
    overrides = {1: strong}

    def per_member(member: object | None = None, settings: Settings | None = None) -> Profile:
        return overrides.get(getattr(member, "id", -1)) or default(member, settings)

    monkeypatch.setattr(profiles, "profile_for", per_member)
    assert asyncio.run(run_turn(Member(1))) == ("Strong", 4)
    assert asyncio.run(run_turn(Member(2))) == ("Local", 1)
