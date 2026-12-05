"""Chat profiles from ``[chat]`` config, and ``profile_for``, the one place
the turn loop learns which model a member talks to."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from eifo_api.chat.models.registry import check_adapter
from eifo_core.settings import ChatCapabilities, ChatPrice, ChatProfile, Settings, get_settings

KEY_ENV_PREFIX = "EIFO_CHAT__KEYS__"


class ChatConfigError(RuntimeError):
    """The ``[chat]`` config cannot be used; raised at startup."""


@dataclass(frozen=True, slots=True)
class Profile:
    """A configured profile plus its secret, resolved from the environment."""

    key: str
    adapter: str
    model: str
    base_url: str
    label: str
    price: ChatPrice
    capabilities: ChatCapabilities
    extra: dict[str, Any] = field(default_factory=dict)
    configured: bool = True
    api_key: str | None = field(default=None, repr=False)


def resolve_key(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The secret for ``name``: only ``EIFO_CHAT__KEYS__<NAME>``, never TOML or DB."""
    env = os.environ if environ is None else environ
    value = env.get(KEY_ENV_PREFIX + name.upper().replace("-", "_"), "")
    return value or None


def make_profile(
    key: str, config: ChatProfile, environ: Mapping[str, str] | None = None
) -> Profile:
    secret = resolve_key(config.key or key, environ)
    return Profile(
        key=key,
        adapter=config.adapter,
        model=config.model,
        base_url=config.base_url,
        label=config.label or key,
        price=config.price,
        capabilities=config.capabilities,
        extra=dict(config.extra),
        configured=secret is not None or not config.requires_key,
        api_key=secret,
    )


def load_profiles(
    settings: Settings, environ: Mapping[str, str] | None = None
) -> dict[str, Profile]:
    return {k: make_profile(k, p, environ) for k, p in settings.chat.profiles.items()}


def startup_check(settings: Settings) -> None:
    """Fail loudly at startup on config that could never work."""
    for key, config in settings.chat.profiles.items():
        if not check_adapter(config.adapter):
            raise ChatConfigError(f"chat profile {key!r}: unknown adapter {config.adapter!r}")
    if settings.chat.active not in settings.chat.profiles:
        raise ChatConfigError(f"chat.active {settings.chat.active!r} is not a profile")


def profile_for(member: object | None = None, settings: Settings | None = None) -> Profile:
    """The profile this member's turns use. In v1: the active one, for everyone.

    The turn loop calls only this. Per-member models change this function and
    nothing else.
    """
    settings = settings or get_settings()
    return make_profile(settings.chat.active, settings.chat.profiles[settings.chat.active])
