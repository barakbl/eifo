"""The chat subset of the MCP tools, in process, as a member with a READ token."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from seed import Seeded
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from eifo_api.chat.bridge import ChatTools, cards_of, get_chat_tools
from eifo_api.chat.prompt import (
    CHAT_TOOLS,
    MAX_CHAT_RESULTS,
    PREFIX_BUDGET_CHARS,
    SHORT_DESCRIPTIONS,
    build_tool_specs,
    render_prefix,
)
from eifo_api.chat.tokens import RENEW_BEFORE, ChatTokenMinter
from eifo_core.enums import OfferType, TitleKind, TokenScope
from eifo_core.models import ApiToken, Availability, Source, Title, User
from eifo_core.tokens import CHAT_TOKEN_LIFETIME, CHAT_TOKEN_NAME, hash_token
from eifo_core.types import utcnow


def run[T](work: Callable[[], Awaitable[T]]) -> T:
    """Run on one event loop, as the app does: the tools hand their requests back to it."""
    return anyio.run(work)


@pytest.fixture
def member(sign_in: SignIn, session_factory: sessionmaker[Session]) -> int:
    sign_in()
    with session_factory() as session:
        return session.scalars(select(User.id)).one()


@pytest.fixture
def tools(app: FastAPI) -> ChatTools:
    return get_chat_tools(app)


@pytest.fixture
def token(app: FastAPI, member: int) -> str:
    return ChatTokenMinter(app.state.session_factory).token_for(member)


def bare(app: FastAPI) -> TestClient:
    """A client with no session cookie, so only the bearer token speaks for it."""
    return TestClient(app, base_url="https://testserver")


def add_titles(session_factory: sessionmaker[Session], count: int) -> list[int]:
    """``count`` more titles, all watchable now and newly arrived."""
    with session_factory() as session:
        netflix = session.scalars(select(Source).where(Source.key == "netflix_il")).one()
        now = utcnow()
        ids: list[int] = []
        for number in range(count):
            title = Title(type=TitleKind.MOVIE, name_en=f"Bulk Film {number}", year=2020)
            session.add(title)
            session.flush()
            session.add(
                Availability(
                    title_id=title.id,
                    source_id=netflix.id,
                    offer_type=OfferType.STREAM,
                    first_seen=now - dt.timedelta(hours=number),
                    last_seen=now,
                )
            )
            ids.append(title.id)
        session.commit()
        return ids


class TestTools:
    def test_every_subset_tool_callable_with_read_token(
        self, tools: ChatTools, token: str, catalog: Seeded
    ) -> None:
        calls: dict[str, dict[str, Any]] = {
            "search_titles": {"query": "Fauda"},
            "find": {"query": "Fauda"},
            "similar_to": {"title_id": catalog.fauda},
            "recommendations": {"services": ["all"]},
            "taste_profile": {},
            "whats_new": {},
        }
        assert set(calls) == set(CHAT_TOOLS)

        async def go() -> dict[str, Any]:
            return {name: await tools.call(token, name, args) for name, args in calls.items()}

        for name, result in run(go).items():
            assert not result.is_error, (name, result.text)
            json.loads(result.text)

    def test_tap_keeps_result_order(
        self,
        tools: ChatTools,
        token: str,
        catalog: Seeded,
        app: FastAPI,
        session_factory: sessionmaker[Session],
    ) -> None:
        add_titles(session_factory, 5)
        client = bare(app)
        result = run(lambda: tools.call(token, "search_titles", {"sort": "name"}))
        shaped = [row["id"] for row in json.loads(result.text)["results"]]
        raw = client.get(
            "/api/v1/titles",
            params={"sort": "name", "available": "current", "page_size": 12},
            headers={"Authorization": f"Bearer {token}"},
        ).json()["items"]
        assert len(shaped) > 1
        assert [card["id"] for card in result.cards] == shaped
        assert result.cards == raw

    def test_limit_cap(
        self,
        tools: ChatTools,
        token: str,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
    ) -> None:
        add_titles(session_factory, 20)
        seen: list[httpx.Request] = []
        original = httpx.Client.send

        def spy(self: httpx.Client, request: httpx.Request, **kwargs: Any) -> httpx.Response:
            seen.append(request)
            return original(self, request, **kwargs)

        httpx.Client.send = spy  # type: ignore[method-assign]
        try:
            searched = run(lambda: tools.call(token, "search_titles", {"limit": 50}))
            arrived = run(lambda: tools.call(token, "whats_new", {"limit": 50}))
        finally:
            httpx.Client.send = original  # type: ignore[method-assign]
        assert len(searched.cards) == MAX_CHAT_RESULTS
        assert len(arrived.cards) == MAX_CHAT_RESULTS
        pages = {
            request.url.path: request.url.params.get("page_size")
            for request in seen
            if request.url.path.endswith(("/titles", "/whats-new"))
        }
        assert set(pages.values()) == {"12"}

    def test_the_server_picks_the_page_not_the_model(
        self,
        tools: ChatTools,
        token: str,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
    ) -> None:
        add_titles(session_factory, 20)
        seen: list[httpx.Request] = []
        original = httpx.Client.send

        def spy(self: httpx.Client, request: httpx.Request, **kwargs: Any) -> httpx.Response:
            seen.append(request)
            return original(self, request, **kwargs)

        httpx.Client.send = spy  # type: ignore[method-assign]
        try:
            first = run(lambda: tools.call(token, "search_titles", {"limit": 5, "sort": "name"}))
            second = run(
                lambda: tools.call(token, "search_titles", {"limit": 5, "sort": "name"}, page=2)
            )
        finally:
            httpx.Client.send = original  # type: ignore[method-assign]
        assert len(first.cards) == MAX_CHAT_RESULTS
        assert second.cards
        assert not {c["id"] for c in first.cards} & {c["id"] for c in second.cards}
        asked = [r.url.params for r in seen if r.url.path.endswith("/titles")]
        assert [(p.get("page_size"), p.get("page")) for p in asked] == [("12", "1"), ("12", "2")]

    def test_similar_to_cards_and_cap(
        self, tools: ChatTools, token: str, catalog: Seeded, client: TestClient
    ) -> None:
        result = run(
            lambda: tools.call(token, "similar_to", {"title_id": catalog.fauda, "limit": 50})
        )
        assert not result.is_error
        shaped = [row["id"] for row in json.loads(result.text)["results"]]
        assert [card["id"] for card in result.cards] == shaped
        assert len(shaped) <= MAX_CHAT_RESULTS

    def test_cards_of_each_shape(self) -> None:
        card = {"id": 7, "name_en": "X"}
        assert cards_of("/titles", {"items": [card]}) == [card]
        assert cards_of("/titles/3/similar", {"items": [card]}) == [card]
        assert cards_of("/whats-new", {"items": [{"title": card, "added_at": "x"}]}) == [card]
        assert cards_of("/me/for-you", [card]) == [card]
        assert cards_of("/me/taste", {"items": [card]}) == []
        assert cards_of("/suggest", {"titles": [card]}) == []
        assert cards_of("/titles", {"items": [{"name": "no id"}]}) == []

    def test_tool_error_returns_text(self, tools: ChatTools, token: str) -> None:
        missing = run(lambda: tools.call(token, "similar_to", {"title_id": 999999}))
        assert missing.is_error and missing.text and missing.cards == []
        unknown = run(lambda: tools.call(token, "get_person", {"person_id": 1}))
        assert unknown.is_error and "get_person" in unknown.text
        invalid = run(lambda: tools.call(token, "search_titles", {"limit": 0}))
        assert invalid.is_error

    def test_revoked_token_is_text_not_an_exception(
        self, tools: ChatTools, token: str, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            session.delete(session.get(ApiToken, hash_token(token)))
            session.commit()
        result = run(lambda: tools.call(token, "taste_profile", {}))
        assert result.is_error and "token" in result.text.lower()

    def test_concurrent_calls_do_not_mix_cards(
        self,
        tools: ChatTools,
        token: str,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
    ) -> None:
        bulk = add_titles(session_factory, 1)

        async def go() -> tuple[Any, Any]:
            first: Any = None
            second: Any = None

            async def one() -> None:
                nonlocal first
                first = await tools.call(token, "search_titles", {"query": "Fauda"})

            async def two() -> None:
                nonlocal second
                second = await tools.call(token, "search_titles", {"query": "Bulk Film"})

            async with anyio.create_task_group() as group:
                group.start_soon(one)
                group.start_soon(two)
            return first, second

        first, second = run(go)
        assert [card["id"] for card in first.cards] == [catalog.fauda]
        assert [card["id"] for card in second.cards] == bulk

    def test_rate_limiter_counts_the_calls(
        self, app: FastAPI, tools: ChatTools, token: str, catalog: Seeded
    ) -> None:
        app.state.settings.rate_limit = True
        calls = [
            run(lambda: tools.call(token, "search_titles", {"query": "Fauda"})) for _ in range(400)
        ]
        assert any(call.is_error for call in calls)


class TestAuthorisation:
    def test_write_route_refused_for_chat_token(
        self, app: FastAPI, token: str, catalog: Seeded
    ) -> None:
        client = bare(app)
        headers = {"Authorization": f"Bearer {token}"}
        written = client.put(
            f"/api/v1/me/items/{catalog.fauda}", json={"status": "watched"}, headers=headers
        )
        assert written.status_code == 403
        minted = client.post(
            "/api/v1/me/tokens", json={"name": "x", "scope": "full"}, headers=headers
        )
        assert minted.status_code == 403
        assert client.get("/api/v1/me/tokens", headers=headers).status_code == 403


class TestPrompt:
    def specs(self, tools: ChatTools) -> list[dict[str, Any]]:
        listed = run(tools._server.list_tools)
        return build_tool_specs(listed)

    def test_prefix_byte_stable_and_within_budget(self, app: FastAPI, tools: ChatTools) -> None:
        first = run(tools.prefix)
        second = run(ChatTools(app).prefix)
        assert first.encode() == second.encode()
        assert len(first) <= PREFIX_BUDGET_CHARS
        # Names go straight to similar_to and search_titles; no find first.
        assert "as a name, Hebrew or English" in first
        assert "by name or title_id" in first
        # Nothing that changes between requests: no date, no member.
        assert not re.search(r"\d{4}-\d{2}-\d{2}", first)
        listed = json.loads(first.split("Tools:\n", 1)[1])
        assert [spec["name"] for spec in listed] == list(CHAT_TOOLS)

    def test_descriptions_replaced_schemas_unchanged(self, tools: ChatTools) -> None:
        listed = {tool.name: tool for tool in run(tools._server.list_tools)}
        specs = self.specs(tools)
        assert [spec["name"] for spec in specs] == list(CHAT_TOOLS)
        for spec in specs:
            assert spec["description"] == SHORT_DESCRIPTIONS[spec["name"]]
            assert spec["description"] != listed[spec["name"]].description
            # The model's copy is the MCP schema minus its prose...
            assert _without_prose(listed[spec["name"]].input_schema) == spec["parameters"]
        # ...and the server it validates against is untouched.
        assert "description" in json.dumps(listed["search_titles"].input_schema)
        assert render_prefix(specs) == run(tools.prefix)


def _without_prose(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {
            key: _without_prose(value)
            for key, value in schema.items()
            if not (key in ("description", "title") and isinstance(value, str))
        }
    if isinstance(schema, list):
        return [_without_prose(value) for value in schema]
    return schema


class TestToken:
    def test_minting(
        self, app: FastAPI, member: int, session_factory: sessionmaker[Session]
    ) -> None:
        minter = ChatTokenMinter(session_factory)
        first = minter.token_for(member)
        assert minter.token_for(member) == first
        with session_factory() as session:
            row = session.get(ApiToken, hash_token(first))
            assert row is not None
            assert row.scope is TokenScope.READ and row.name == CHAT_TOKEN_NAME
            assert row.client_id is None
            assert row.expires_at is not None
            assert abs(row.expires_at - (utcnow() + CHAT_TOKEN_LIFETIME)) < dt.timedelta(minutes=1)
            assert first not in (row.token_hash, row.name)

    def test_renews_near_expiry_and_cleans_up(
        self, member: int, session_factory: sessionmaker[Session]
    ) -> None:
        minter = ChatTokenMinter(session_factory)
        first = minter.token_for(member)
        with session_factory() as session:
            row = session.get(ApiToken, hash_token(first))
            assert row is not None
            row.expires_at = utcnow() - dt.timedelta(seconds=1)
            session.commit()
        minter._held[member] = (first, utcnow() + RENEW_BEFORE - dt.timedelta(seconds=1))
        second = minter.token_for(member)
        assert second != first
        with session_factory() as session:
            assert session.get(ApiToken, hash_token(first)) is None
            assert session.get(ApiToken, hash_token(second)) is not None

    def test_hidden_from_token_list(
        self, client: TestClient, sign_in: SignIn, member: int, token: str
    ) -> None:
        assert client.get("/api/v1/me/tokens").json() == []
        csrf = client.get("/api/v1/me").json()["csrf_token"]
        made = client.post(
            "/api/v1/me/tokens",
            json={"name": "mine", "scope": "read"},
            headers={"X-CSRF-Token": csrf},
        )
        assert made.status_code == 201
        assert [row["name"] for row in client.get("/api/v1/me/tokens").json()] == ["mine"]
        reserved = client.post(
            "/api/v1/me/tokens",
            json={"name": CHAT_TOKEN_NAME, "scope": "read"},
            headers={"X-CSRF-Token": csrf},
        )
        assert reserved.status_code == 422
