"""Adapter names from config to the classes that speak to a vendor."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from eifo_api.chat.models.base import ChatModel

if TYPE_CHECKING:
    from eifo_api.chat.profiles import Profile

AdapterFactory = Callable[["Profile"], ChatModel]

ADAPTERS: dict[str, AdapterFactory] = {}


def register_adapter(name: str, factory: AdapterFactory) -> None:
    """Make ``adapter = "<name>"`` in a profile build ``factory(profile)``."""
    ADAPTERS[name] = factory


def check_adapter(name: str) -> bool:
    return name in ADAPTERS


def build_model(profile: Profile) -> ChatModel:
    try:
        factory = ADAPTERS[profile.adapter]
    except KeyError:
        raise KeyError(f"unknown chat adapter {profile.adapter!r}") from None
    return factory(profile)


def _openai(profile: Profile) -> ChatModel:
    raise NotImplementedError("the openai adapter arrives in ticket 3 (#193)")


register_adapter("openai", _openai)
