"""Keep ``eval``-marked tests (they need a live model) out of every normal run."""

from __future__ import annotations

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if "eval" in str(config.getoption("-m", default="") or ""):
        return
    skip = pytest.mark.skip(reason="eval: needs a live model; run with -m eval")
    for item in items:
        if item.get_closest_marker("eval") is not None:
            item.add_marker(skip)
