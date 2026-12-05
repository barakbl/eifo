from __future__ import annotations

from eifo_api.chat import Usage, cost_micro_usd
from eifo_core.settings import ChatPrice, Settings


def test_local_profile_is_free() -> None:
    price = Settings().chat.profiles["local"].price
    assert cost_micro_usd(price, Usage(1000, 1000, 1000, 1000)) == 0


def test_paid_price_is_exact() -> None:
    price = ChatPrice(
        input=3_000_000, cached_read=300_000, cache_write=3_750_000, output=15_000_000
    )
    assert cost_micro_usd(price, Usage(input=1000, output=100)) == 3000 + 1500
    # Cached reads are priced on their own line.
    assert cost_micro_usd(price, Usage(cached_read=10_000)) == 3000
    assert cost_micro_usd(price, Usage(cache_write=1000)) == 3750


def test_rounds_half_up() -> None:
    price = ChatPrice(input=500_000)
    assert cost_micro_usd(price, Usage(input=1)) == 1
    assert cost_micro_usd(price, Usage(input=0)) == 0
    assert cost_micro_usd(ChatPrice(input=400_000), Usage(input=1)) == 0


def test_projected_cost_and_budget() -> None:
    from eifo_api.chat.cost import over_budget, projected_cost_micro_usd

    price = ChatPrice(input=3_000_000, output=15_000_000)
    per_turn = Usage(input=1000, output=100)
    assert projected_cost_micro_usd(price, per_turn, 10) == 45_000
    assert projected_cost_micro_usd(price, per_turn, -1) == 0
    assert over_budget(10, None) is False
    assert over_budget(9, 10) is False
    assert over_budget(10, 10) is True
    assert over_budget(0, 0) is True
