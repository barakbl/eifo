"""The instant paths over HTTP: starters, refine chips and the exact title match."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from seed import Seeded
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_chat_router import (  # noqa: F401  (the autouse member fixture)
    CONFIG,
    _signed_in_user_is_a_member,
    frames,
    install,
    post,
    set_toggle,
)
from turn_fakes import StubTools, card, listing

from eifo_api.chat.instant import RECIPES
from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.security import CSRF_HEADER
from eifo_core.models import ChatConversation, ChatTurn, ChatUsageDay, Title

API = "/api/v1/me/chat"


def recipe(client: TestClient, csrf: str, key: str, **body: Any) -> Any:
    return client.post(f"{API}/recipes/{key}", json=body, headers={CSRF_HEADER: csrf})


def refine(client: TestClient, csrf: str, **body: Any) -> Any:
    return client.post(f"{API}/refine", json=body, headers={CSRF_HEADER: csrf})


def title_id(factory: sessionmaker[Session], name: str) -> int:
    with factory() as session:
        return session.scalars(select(Title.id).where(Title.name_en == name)).one()


@pytest.fixture
def on(session_factory: sessionmaker[Session], sign_in: SignIn) -> str:
    set_toggle(session_factory, "on")
    return sign_in()


class TestRecipes:
    def test_a_starter_streams_a_turns_events_without_the_model(
        self, client: TestClient, app: FastAPI, on: str
    ) -> None:
        stub = install(app, FakeChatModel([]))  # a model call would raise

        got = frames(recipe(client, on, "short_comedies", lang="en"))

        assert [n for n, _ in got] == ["turn", "status", "results", "text", "text", "done"]
        assert got[2][1]["tool"] == "search_titles"
        assert [c["id"] for c in got[2][1]["cards"]] == [1, 2]
        assert got[2][1]["refine"]
        assert got[-1][1]["outcome"] == "recipe"
        _, name, args = stub.calls[0]
        assert name == "search_titles"
        assert args["genres"] == ["Comedy"] and args["max_minutes"] == 100

    def test_it_is_stored_and_costs_no_quota(
        self, client: TestClient, app: FastAPI, on: str, session_factory: sessionmaker[Session]
    ) -> None:
        install(app, FakeChatModel([]), StubTools({"whats_new": listing(card(1), card(2))}))

        got = frames(recipe(client, on, "whats_new_mine", lang="en"))

        with session_factory() as session:
            turn = session.scalars(select(ChatTurn)).one()
            assert turn.outcome == "recipe"
            assert turn.profile_key == "instant"
            assert turn.message == "What's new on my services"
            assert turn.result_ids == [1, 2]
            assert session.scalars(select(ChatUsageDay)).one().turns == 0
        assert got[-1][1]["turn_id"] == turn.id

    def test_it_continues_a_conversation(
        self, client: TestClient, app: FastAPI, on: str, session_factory: sessionmaker[Session]
    ) -> None:
        install(app, FakeChatModel([]))
        first = frames(recipe(client, on, "top_picks_tonight"))
        conversation = first[0][1]["conversation_id"]

        again = frames(recipe(client, on, "whats_new_mine", conversation_id=conversation))

        assert again[0][1]["conversation_id"] == conversation
        with session_factory() as session:
            assert len(list(session.scalars(select(ChatConversation)))) == 1

    def test_an_unknown_starter_is_404_and_makes_no_conversation(
        self, client: TestClient, app: FastAPI, on: str, session_factory: sessionmaker[Session]
    ) -> None:
        install(app, FakeChatModel([]))

        assert recipe(client, on, "nope").status_code == 404
        with session_factory() as session:
            assert not list(session.scalars(select(ChatConversation)))

    def test_it_does_not_take_the_model_slot(
        self, client: TestClient, app: FastAPI, on: str
    ) -> None:
        install(app, FakeChatModel([]))

        def refuse(user_id: int) -> None:
            raise AssertionError("an instant path must not take the slot")

        app.state.chat_runtime.slot = refuse

        assert recipe(client, on, "whats_new_mine").status_code == 200

    def test_a_failing_tool_is_an_error_event(
        self, client: TestClient, app: FastAPI, on: str
    ) -> None:
        class Broken(StubTools):
            async def call(self, token: str, name: str, arguments: dict[str, Any]) -> Any:
                raise RuntimeError("boom")

        install(app, FakeChatModel([]), Broken())

        got = frames(recipe(client, on, "whats_new_mine", lang="en"))

        assert [n for n, _ in got] == ["turn", "status", "error", "done"]
        assert got[-1][1]["outcome"] == "failed"

    def test_needs_csrf_and_the_toggle(
        self, client: TestClient, app: FastAPI, on: str, session_factory: sessionmaker[Session]
    ) -> None:
        install(app, FakeChatModel([]))
        assert client.post(f"{API}/recipes/whats_new_mine", json={}).status_code == 403
        set_toggle(session_factory, "off")
        assert recipe(client, on, "whats_new_mine").status_code == 404

    def test_anonymous_with_the_toggle_off_is_404(self, client: TestClient) -> None:
        assert client.post(f"{API}/recipes/whats_new_mine", json={}).status_code == 404
        assert client.post(f"{API}/refine", json={}).status_code == 404


class TestConfigStarters:
    @pytest.mark.parametrize(
        ("lang", "first"), [("en", "What's new on my services"), ("he", "מה חדש בשירותים שלי")]
    )
    def test_starters_in_the_language(
        self, client: TestClient, app: FastAPI, on: str, lang: str, first: str
    ) -> None:
        install(app, FakeChatModel([]))

        body = client.get(CONFIG, params={"lang": lang}).json()

        assert [s["key"] for s in body["starters"]] == list(RECIPES)
        assert body["starters"][0]["label"] == first


class TestRefine:
    def test_re_runs_with_the_edited_arguments(
        self, client: TestClient, app: FastAPI, on: str, session_factory: sessionmaker[Session]
    ) -> None:
        stub = install(app, FakeChatModel([]))
        conversation = frames(recipe(client, on, "short_comedies"))[0][1]["conversation_id"]

        got = frames(
            refine(
                client,
                on,
                conversation_id=conversation,
                tool="search_titles",
                args={"genres": ["Comedy"], "type": "movie", "evil": 1},
                label="Higher score",
                lang="en",
            )
        )

        assert got[-1][1]["outcome"] == "refine"
        assert stub.calls[-1][2] == {"genres": ["Comedy"], "type": "movie"}  # "evil" dropped
        with session_factory() as session:
            turns = list(session.scalars(select(ChatTurn).order_by(ChatTurn.id)))
            assert turns[-1].message == "Higher score"
            assert session.scalars(select(ChatUsageDay)).one().turns == 0

    def test_only_listing_tools_may_be_called(
        self, client: TestClient, app: FastAPI, on: str
    ) -> None:
        stub = install(app, FakeChatModel([]))
        conversation = frames(recipe(client, on, "whats_new_mine"))[0][1]["conversation_id"]

        response = refine(client, on, conversation_id=conversation, tool="taste_profile", args={})

        assert response.status_code == 422
        assert [c[1] for c in stub.calls] == ["whats_new"]

    def test_a_missing_conversation_is_404(self, client: TestClient, app: FastAPI, on: str) -> None:
        install(app, FakeChatModel([]))
        response = refine(client, on, conversation_id=9999, tool="whats_new", args={})
        assert response.status_code == 404


def more(client: TestClient, csrf: str, **body: Any) -> Any:
    return client.post(f"{API}/more", json=body, headers={CSRF_HEADER: csrf})


class TestMore:
    def test_returns_the_next_page_without_a_turn_or_quota(
        self, client: TestClient, app: FastAPI, on: str, session_factory: sessionmaker[Session]
    ) -> None:
        stub = install(app, FakeChatModel([]))
        stub.answers["search_titles"] = listing(card(40, "Page two"), total=30)
        conversation = frames(recipe(client, on, "short_comedies"))[0][1]["conversation_id"]
        with session_factory() as session:
            turns = len(list(session.scalars(select(ChatTurn))))

        response = more(
            client,
            on,
            conversation_id=conversation,
            tool="search_titles",
            args={"genres": ["Comedy"], "unknown": 1},
            page=2,
        )

        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "cards": [card(40, "Page two")],
            "total": 30,
            "page": 2,
            "has_more": True,
        }
        assert stub.calls[-1][2] == {"genres": ["Comedy"]}
        assert stub.pages[-1] == 2
        with session_factory() as session:
            assert len(list(session.scalars(select(ChatTurn)))) == turns
            assert session.scalars(select(ChatUsageDay)).one().turns == 0

    def test_the_last_page_says_so(self, client: TestClient, app: FastAPI, on: str) -> None:
        stub = install(app, FakeChatModel([]))
        stub.answers["search_titles"] = listing(card(40), total=15)
        conversation = frames(recipe(client, on, "short_comedies"))[0][1]["conversation_id"]

        body = more(client, on, conversation_id=conversation, tool="search_titles", page=2).json()

        assert body["has_more"] is False

    @pytest.mark.parametrize("tool", ["whats_new", "taste_profile", "find"])
    def test_only_a_pageable_listing_may_load_more(
        self, client: TestClient, app: FastAPI, on: str, tool: str
    ) -> None:
        install(app, FakeChatModel([]))
        conversation = frames(recipe(client, on, "short_comedies"))[0][1]["conversation_id"]
        assert more(client, on, conversation_id=conversation, tool=tool, page=2).status_code == 422

    def test_page_one_is_not_a_more(self, client: TestClient, app: FastAPI, on: str) -> None:
        install(app, FakeChatModel([]))
        conversation = frames(recipe(client, on, "short_comedies"))[0][1]["conversation_id"]
        response = more(client, on, conversation_id=conversation, tool="search_titles", page=1)
        assert response.status_code == 422

    def test_a_missing_conversation_is_404(self, client: TestClient, app: FastAPI, on: str) -> None:
        install(app, FakeChatModel([]))
        response = more(client, on, conversation_id=9999, tool="search_titles", page=2)
        assert response.status_code == 404

    def test_needs_a_signed_in_member(self, client: TestClient, app: FastAPI, on: str) -> None:
        install(app, FakeChatModel([]))
        client.cookies.clear()
        response = client.post(
            f"{API}/more", json={"conversation_id": 1, "tool": "search_titles", "page": 2}
        )
        assert response.status_code in (401, 403)


class TestTitleMatch:
    def stub(self, app: FastAPI, factory: sessionmaker[Session]) -> StubTools:
        fauda = title_id(factory, "Fauda")
        return install(
            app,
            FakeChatModel([]),  # the model must not be reached
            StubTools({"search_titles": listing(card(fauda, "Fauda"), card(fauda + 100, "Other"))}),
        )

    @pytest.mark.parametrize("message", ["Fauda", "fauda", "  FAUDA ", "פאודה"])
    def test_an_exact_title_is_shown_at_once(
        self,
        client: TestClient,
        app: FastAPI,
        on: str,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
        message: str,
    ) -> None:
        stub = self.stub(app, session_factory)

        got = frames(post(client, on, message=message, lang="en"))

        assert [n for n, _ in got][:3] == ["turn", "status", "results"]
        results = got[2][1]
        assert [c["id"] for c in results["cards"]] == [title_id(session_factory, "Fauda")]
        assert results["total"] == 1
        assert results["refine"] == []
        assert got[-1][1]["outcome"] == "title_match"
        assert stub.calls[0][1] == "search_titles"
        with session_factory() as session:
            assert sum(u.turns for u in session.scalars(select(ChatUsageDay))) == 0

    @pytest.mark.parametrize("message", ["Faud", "Fauda season", "fau"])
    def test_a_partial_match_goes_to_the_model(
        self,
        client: TestClient,
        app: FastAPI,
        on: str,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
        message: str,
    ) -> None:
        install(app, FakeChatModel([]))  # empty script: the model path errors, the match does not

        got = frames(post(client, on, message=message, lang="en"))

        assert "results" not in [n for n, _ in got]
        assert got[-1][1]["outcome"] != "title_match"
