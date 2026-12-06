"""Chat profiles from ``[chat]`` config, and ``profile_for``, the one place
the turn loop learns which model a member talks to."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from eifo_api.chat.models.registry import check_adapter
from eifo_core.settings import ChatCapabilities, ChatPrice, ChatProfile, Settings, get_settings

logger = logging.getLogger(__name__)

KEY_ENV_PREFIX = "EIFO_CHAT__KEYS__"

#: Profile keys already reported as having no ``base_url``, so the log says it once.
_warned_no_base_url: set[str] = set()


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
    #: Who receives the member's messages ("Anthropic"); empty for a local model.
    provider: str = ""
    #: Monthly spend cap in micro-dollars, or None for no cap.
    monthly_budget_micro_usd: int | None = None
    #: The profile's own first-use notice per language; empty means the default.
    notice_en: str = ""
    notice_he: str = ""

    @property
    def notice_key(self) -> str:
        """Changes when the provider or model does, so the first-use notice shows again."""
        return f"{self.provider or 'local'}:{self.model}"


def resolve_key(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The secret for ``name``: only ``EIFO_CHAT__KEYS__<NAME>``, never TOML or DB."""
    env = os.environ if environ is None else environ
    value = env.get(KEY_ENV_PREFIX + name.upper().replace("-", "_"), "")
    return value or None


def make_profile(
    key: str, config: ChatProfile, environ: Mapping[str, str] | None = None
) -> Profile:
    secret = resolve_key(config.key or key, environ)
    # An openai-adapter profile with no address would make the SDK use its own
    # default, api.openai.com: never send a member's message there by accident.
    no_address = config.adapter == "openai" and not config.base_url.strip()
    if no_address and key not in _warned_no_base_url:
        _warned_no_base_url.add(key)
        logger.warning("chat profile %r has no base_url; treating it as not configured", key)
    return Profile(
        key=key,
        adapter=config.adapter,
        model=config.model,
        base_url=config.base_url,
        label=config.label or key,
        price=config.price,
        capabilities=config.capabilities,
        extra=dict(config.extra),
        configured=not no_address and (secret is not None or not config.requires_key),
        api_key=secret,
        provider=config.provider,
        notice_en=config.notice_en,
        notice_he=config.notice_he,
        monthly_budget_micro_usd=config.monthly_budget_micro_usd,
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
    # Not an error: the deadline spans several steps while the timeout is per read, so a
    # shorter deadline is legal, and a half-edited config must not stop the app booting.
    if settings.chat.turn_deadline_seconds < settings.chat.provider_timeout_seconds:
        logger.warning(
            "chat turn_deadline_seconds (%g) is shorter than provider_timeout_seconds (%g): "
            "the provider timeout can never fire, a slow model step ends as truncated",
            settings.chat.turn_deadline_seconds,
            settings.chat.provider_timeout_seconds,
        )


def profile_for(member: object | None = None, settings: Settings | None = None) -> Profile:
    """The profile this member's turns use.

    The turn loop calls only this. A member whose ``chat_tier`` maps (in
    ``[chat.tiers]``) to a configured profile gets it; everyone else, and a
    paid profile with no key, gets the active one.
    """
    settings = settings or get_settings()
    chat = settings.chat
    tier = getattr(member, "chat_tier", None)
    key = chat.tiers.get(tier) if isinstance(tier, str) else None
    if key is not None:
        paid = make_profile(key, chat.profiles[key])
        if paid.configured:
            return paid
    return make_profile(chat.active, chat.profiles[chat.active])


def fallback_for(profile: Profile, settings: Settings | None = None) -> Profile | None:
    """The profile tried once if ``profile`` is unavailable, if one is set and has its key."""
    chat = (settings or get_settings()).chat
    key = chat.fallbacks.get(profile.key)
    if key is None:
        return None
    other = make_profile(key, chat.profiles[key])
    return other if other.configured else None


def salted_user_hash(member_id: str, salt: str | None = None) -> str | None:
    """An opaque id for the provider's abuse checks, or None when no salt is set.

    HMAC-SHA256 with ``EIFO_CHAT__KEYS__USER_SALT``: stable per member, not
    reversible, and unusable without the salt. Without a salt nothing is sent.
    """
    salt = resolve_key("user_salt") if salt is None else salt
    if not salt:
        return None
    return hmac.new(salt.encode(), str(member_id).encode(), hashlib.sha256).hexdigest()
