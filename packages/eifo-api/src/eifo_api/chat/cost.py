"""What a model step cost, in micro-dollars."""

from __future__ import annotations

from eifo_api.chat.messages import Usage
from eifo_core.settings import ChatPrice

_PER = 1_000_000


def cost_micro_usd(price: ChatPrice, usage: Usage) -> int:
    """Price (micro-dollars per million tokens) times tokens, rounded half up.

    Zero for the local profile, whose price is all zeros.
    """
    total = (
        price.input * usage.input
        + price.cached_read * usage.cached_read
        + price.cache_write * usage.cache_write
        + price.output * usage.output
    )
    return (total + _PER // 2) // _PER
