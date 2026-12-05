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


def build_model_for(profile: Profile, fallback: Profile | None = None) -> ChatModel:
    """The model for ``profile``, backed by ``fallback`` (another vendor) when given."""
    model = build_model(profile)
    if fallback is None:
        return model
    from eifo_api.chat.models.fallback import FallbackModel

    return FallbackModel(model, build_model(fallback))


def _openai(profile: Profile) -> ChatModel:
    # Imported here so the API starts without the ``chat`` extra until a chat
    # profile is actually built.
    try:
        from eifo_api.chat.models.openai_compat import OpenAICompatModel
    except ModuleNotFoundError as exc:
        if exc.name != "openai":
            raise
        raise RuntimeError("the openai chat adapter needs the SDK: install eifo-api[chat]") from exc
    from eifo_core.settings import get_settings

    return OpenAICompatModel(profile, timeout_seconds=get_settings().chat.provider_timeout_seconds)


register_adapter("openai", _openai)


def _anthropic(profile: Profile) -> ChatModel:
    try:
        from eifo_api.chat.models.anthropic import AnthropicModel
    except ModuleNotFoundError as exc:
        if exc.name != "anthropic":
            raise
        raise RuntimeError(
            "the anthropic chat adapter needs the SDK: install eifo-api[chat]"
        ) from exc
    from eifo_core.settings import get_settings

    return AnthropicModel(profile, timeout_seconds=get_settings().chat.provider_timeout_seconds)


register_adapter("anthropic", _anthropic)
