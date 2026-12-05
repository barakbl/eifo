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


def projected_cost_micro_usd(price: ChatPrice, per_turn: Usage, turns: int) -> int:
    """What ``turns`` turns of the typical ``per_turn`` usage would cost one profile."""
    return cost_micro_usd(price, per_turn) * max(turns, 0)


def over_budget(spent_micro_usd: int, cap_micro_usd: int | None) -> bool:
    """Whether a profile's month is spent. No cap never trips; a cap of 0 always does."""
    return cap_micro_usd is not None and spent_micro_usd >= cap_micro_usd
