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


def _tiered(**extra: object) -> Settings:
    from eifo_core.settings import ChatConfig, ChatProfile

    paid = ChatProfile(
        adapter="anthropic",
        model="claude-test",
        requires_key=True,
        provider="Anthropic",
        capabilities=ChatCapabilities(advice=True, max_steps=4),
    )
    chat = ChatConfig(
        profiles={"local": ChatProfile(), "claude": paid}, tiers={"paid": "claude"}, **extra
    )
    return Settings(chat=chat)


@dataclass(frozen=True)
class Tiered:
    chat_tier: str | None


def test_paid_member_gets_the_paid_profile_with_capabilities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EIFO_CHAT__KEYS__CLAUDE", "sk-test")
    got = profiles.profile_for(Tiered("paid"), _tiered())
    assert got.key == "claude" and got.provider == "Anthropic"
    assert got.capabilities.advice is True and got.capabilities.max_steps == 4
    assert got.notice_key == "Anthropic:claude-test"


def test_everyone_else_keeps_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EIFO_CHAT__KEYS__CLAUDE", "sk-test")
    settings = _tiered()
    for member in (Tiered(None), Tiered("free"), Tiered("unknown"), None, Member(1)):
        got = profiles.profile_for(member, settings)
        assert got.key == "local" and got.capabilities.advice is False
    assert profiles.profile_for(Tiered(None), settings).notice_key == "local:qwen3-4b-instruct-2507"


def test_paid_profile_without_a_key_falls_back_to_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EIFO_CHAT__KEYS__CLAUDE", raising=False)
    assert profiles.profile_for(Tiered("paid"), _tiered()).key == "local"


def test_fallback_for(monkeypatch: pytest.MonkeyPatch) -> None:
    from eifo_core.settings import ChatConfig, ChatProfile

    chat = ChatConfig(
        profiles={
            "local": ChatProfile(base_url="http://127.0.0.1:8080/v1"),
            "claude": ChatProfile(adapter="anthropic", requires_key=True),
            "other": ChatProfile(base_url="https://api.example.com/v1", requires_key=True),
        },
        fallbacks={"claude": "other"},
    )
    settings = Settings(chat=chat)
    claude = profiles.make_profile("claude", chat.profiles["claude"], {})
    monkeypatch.delenv("EIFO_CHAT__KEYS__OTHER", raising=False)
    assert profiles.fallback_for(claude, settings) is None  # no key for the fallback
    monkeypatch.setenv("EIFO_CHAT__KEYS__OTHER", "k")
    got = profiles.fallback_for(claude, settings)
    assert got is not None and got.key == "other"
    local = profiles.make_profile("local", chat.profiles["local"], {})
    assert profiles.fallback_for(local, settings) is None


def test_salted_user_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    h = profiles.salted_user_hash("a@b.c", "salt")
    assert h is not None and "a@b.c" not in h and len(h) == 64
    assert h == profiles.salted_user_hash("a@b.c", "salt")
    assert h != profiles.salted_user_hash("a@b.c", "other")
    monkeypatch.delenv("EIFO_CHAT__KEYS__USER_SALT", raising=False)
    assert profiles.salted_user_hash("a@b.c") is None
    monkeypatch.setenv("EIFO_CHAT__KEYS__USER_SALT", "salt")
    assert profiles.salted_user_hash("a@b.c") == h


def test_build_model_for_wraps_a_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    from eifo_api.chat.models.fallback import FallbackModel
    from eifo_api.chat.models.registry import ADAPTERS, build_model_for

    monkeypatch.setitem(
        ADAPTERS,
        "openai",
        lambda p: FakeChatModel([], label=p.label),  # type: ignore[arg-type,return-value]
    )
    settings = _tiered()
    local = profiles.make_profile("local", settings.chat.profiles["local"], {})
    assert isinstance(build_model_for(local), FakeChatModel)
    wrapped = build_model_for(local, local)
    assert isinstance(wrapped, FallbackModel)
