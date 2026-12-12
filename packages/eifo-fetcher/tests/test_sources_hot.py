"""HOT declares itself and says plainly that there is nothing to read."""

from __future__ import annotations

import pytest

from eifo_core.enums import SourceKind
from eifo_fetcher.sources.base import FetchContext, RawItem
from eifo_fetcher.sources.hot import CATALOG_URL, HotCatalogError, HotPlugin


def test_declared_off_and_partial() -> None:
    (info,) = HotPlugin().sources()

    assert info.key == "hot"
    assert info.partial is True
    assert info.default_enabled is False


def test_declared_as_subscription_with_catalog_url() -> None:
    (info,) = HotPlugin().sources()

    assert info.kind == SourceKind.SUBSCRIPTION
    assert info.website_url == CATALOG_URL


def test_fetch_failure_is_not_swallowed(http: object, settings: object) -> None:
    """A sync must end FAILED, never look like an empty-but-complete catalog."""
    ctx = FetchContext(source_key="hot", http=http, settings=settings)  # type: ignore[arg-type]
    items: list[RawItem] = []

    with pytest.raises(HotCatalogError):
        for item in HotPlugin().fetch(ctx):
            items.append(item)

    assert items == []


def test_fetch_says_there_is_no_public_catalog(http: object, settings: object) -> None:
    ctx = FetchContext(source_key="hot", http=http, settings=settings)  # type: ignore[arg-type]

    with pytest.raises(HotCatalogError, match="no public catalog"):
        list(HotPlugin().fetch(ctx))
