"""POST /me/chat/turns and GET /me/chat/config over HTTP: the toggle, auth and the stream."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from httpx import Response
from providers import GOOGLE_EMAIL
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from turn_fakes import ProbedModel, StubTools, card, listing

from eifo_api.chat.instant import RECIPES
from eifo_api.chat.messages import TextDelta, ToolCallDone
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.runtime import ChatRuntime
from eifo_api.routers.chat import CHAT_TOGGLE
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import MemberRole
from eifo_core.models import ChatConversation, ChatTurn, FeatureToggle, Member

TURNS = "/api/v1/me/chat/turns"
CONFIG = "/api/v1/me/chat/config"


@pytest.fixture(autouse=True)
def _signed_in_user_is_a_member(session_factory: sessionmaker[Session]) -> None:
    """Chat is for members: the account ``sign_in`` creates is on the allow-list."""
    with session_factory() as session:
        session.add(Member(email=GOOGLE_EMAIL, role=MemberRole.MEMBER))
        session.commit()


def set_toggle(factory: sessionmaker[Session], state: str) -> None:
    with factory() as session:
        row = session.get(FeatureToggle, CHAT_TOGGLE)
        if row is None:
            session.add(FeatureToggle(name=CHAT_TOGGLE, state=state))
        else:
            row.state = state
        session.commit()


def install(app: FastAPI, model: FakeChatModel, tools: StubTools | None = None) -> StubTools:
    stub = tools or StubTools({"search_titles": listing(card(1, "Fauda"), card(2, "Foxtrot"))})
    app.state.chat_runtime = ChatRuntime(app, model_factory=lambda profile: model, tools=stub)
    return stub


def search_turn() -> Turn:
    call = ToolCallDone("c1", "search_titles", {"genres": ["Comedy"], "services": ["mine"]})
    return Turn((call,), stop="tools")


def frames(response: Response) -> list[tuple[str, Any]]:
    """The ``(event, data)`` pairs of an SSE body; comments are skipped."""
    found: list[tuple[str, Any]] = []
    for block in response.text.split("\n\n"):
        lines = [line for line in block.splitlines() if not line.startswith(":")]
        if not lines:
            continue
        event = next(line[7:] for line in lines if line.startswith("event: "))
        data = next(line[6:] for line in lines if line.startswith("data: "))
        found.append((event, json.loads(data)))
    return found


def post(client: TestClient, csrf: str, **body: Any) -> Response:
    return client.post(TURNS, json=body, headers={CSRF_HEADER: csrf})


class TestToggle:
    @pytest.mark.parametrize("state", [None, "off", "testers"])
    def test_off_is_404_even_to_a_signed_in_member(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
        state: str | None,
    ) -> None:
        install(app, FakeChatModel([]))
        csrf = sign_in()
        if state is not None:
            set_toggle(session_factory, state)  # testers: this address is not on the list

        assert client.get(CONFIG).status_code == 404
        assert post(client, csrf, message="hi").status_code == 404

    def test_off_is_404_to_an_anonymous_caller_too(self, client: TestClient) -> None:
        # Not 401: nothing says the feature exists.
        assert client.get(CONFIG).status_code == 404
        assert client.post(TURNS, json={"message": "hi"}).status_code == 404

    def test_on_but_anonymous_is_401(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        set_toggle(session_factory, "on")
        assert client.get(CONFIG).status_code == 401
        assert client.post(TURNS, json={"message": "hi"}).status_code == 401

    def test_a_posted_turn_needs_the_csrf_token(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([]))
        sign_in()
        set_toggle(session_factory, "on")
        assert client.post(TURNS, json={"message": "hi"}).status_code == 403


class TestTurns:
    def test_streams_the_events_in_order(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        stub = install(app, FakeChatModel([search_turn()]))
        csrf = sign_in()
        set_toggle(session_factory, "on")

        response = post(client, csrf, message="comedies on my services", lang="en")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-accel-buffering"] == "no"
        got = frames(response)
        assert [name for name, _ in got] == [
            "turn",
            "status",
            "results",
            "text",
            "text",
            "done",
        ]
        by_name = dict(got)
        assert by_name["turn"]["profile"] == "Local"
        assert by_name["status"]["tool"] == "search_titles"
        assert [c["id"] for c in by_name["results"]["cards"]] == [1, 2]
        assert got[3][1]["text"] == "Comedies on your services"
        assert by_name["done"]["outcome"] == "listed"
        # The tool ran as the member, with the minted token.
        assert stub.calls[0][1] == "search_titles"
        assert stub.calls[0][0]

    def test_records_the_turn_and_continues_a_conversation(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([search_turn(), search_turn()]))
        csrf = sign_in()
        set_toggle(session_factory, "on")

        first = frames(post(client, csrf, message="one"))
        conversation = first[0][1]["conversation_id"]
        second = frames(post(client, csrf, message="two", conversation_id=conversation))

        assert second[0][1]["conversation_id"] == conversation
        with session_factory() as session:
            turns = list(session.scalars(select(ChatTurn).order_by(ChatTurn.id)))
            assert [t.message for t in turns] == ["one", "two"]
            assert {t.conversation_id for t in turns} == {conversation}
            assert session.scalars(select(ChatConversation)).one().title == "one"

    def test_the_language_comes_from_the_body_or_the_header(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([search_turn(), search_turn()]))
        csrf = sign_in()
        set_toggle(session_factory, "on")

        from_body = frames(post(client, csrf, message="x", lang="he"))
        from_header = frames(
            client.post(
                TURNS,
                json={"message": "y"},
                headers={CSRF_HEADER: csrf, "Accept-Language": "he-IL,he;q=0.9"},
            )
        )

        assert from_body[3][1]["text"] == "קומדיות בשירותים שלך"
        assert from_header[3][1]["text"] == "קומדיות בשירותים שלך"

    def test_a_down_runtime_is_an_error_event_and_the_site_still_answers(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        from eifo_api.chat.models.errors import ModelUnavailable

        class Down(FakeChatModel):
            async def stream(self, request: Any) -> Any:
                raise ModelUnavailable("refused")

        install(app, Down([]))
        csrf = sign_in()
        set_toggle(session_factory, "on")

        got = frames(post(client, csrf, message="hi"))

        assert [name for name, _ in got] == ["turn", "error", "done"]
        assert got[1][1]["code"] == "unavailable"
        assert client.get("/api/v1/meta").status_code == 200

    def test_a_clarifying_question_streams_as_text(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([Turn((TextDelta("Which service?"),))]))
        csrf = sign_in()
        set_toggle(session_factory, "on")

        got = frames(post(client, csrf, message="something"))

        assert [name for name, _ in got] == ["turn", "text", "done"]
        assert got[1][1]["kind"] == "question"

    @pytest.mark.parametrize("body", [{"message": ""}, {"message": "   "}, {"message": "x" * 501}])
    def test_a_bad_message_is_400(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
        body: dict[str, Any],
    ) -> None:
        install(app, FakeChatModel([]))
        csrf = sign_in()
        set_toggle(session_factory, "on")
        assert client.post(TURNS, json=body, headers={CSRF_HEADER: csrf}).status_code == 400

    def test_a_missing_message_is_422(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([]))
        csrf = sign_in()
        set_toggle(session_factory, "on")
        assert client.post(TURNS, json={}, headers={CSRF_HEADER: csrf}).status_code == 422

    def test_somebody_elses_or_a_missing_conversation_is_404(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([]))
        csrf = sign_in()
        set_toggle(session_factory, "on")
        assert post(client, csrf, message="hi", conversation_id=9999).status_code == 404

    def test_a_locked_conversation_is_409(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([search_turn()]))
        csrf = sign_in()
        set_toggle(session_factory, "on")
        conversation = frames(post(client, csrf, message="one"))[0][1]["conversation_id"]
        with session_factory() as session:
            row = session.get(ChatConversation, conversation)
            assert row is not None
            row.locked = True
            session.commit()

        assert post(client, csrf, message="two", conversation_id=conversation).status_code == 409


class TestConfig:
    def test_reports_the_model_and_todays_use(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([search_turn()]))
        csrf = sign_in()
        set_toggle(session_factory, "on")

        before = client.get(CONFIG)
        post(client, csrf, message="hi")
        after = client.get(CONFIG)

        assert before.status_code == 200
        assert before.headers["cache-control"] == "no-store"
        body = before.json()
        notice = body.pop("notice")
        assert notice["seen"] is False
        assert notice["key"] == "local:qwen3-4b-instruct-2507"
        assert [s["key"] for s in body.pop("starters")] == list(RECIPES)
        assert body == {
            "available": True,
            "label": "Local",
            "profile": "local",
            "turns_left": 40,
            "turns_today": 0,
            "debug": False,
        }
        assert after.json()["turns_today"] == 1
        assert after.json()["turns_left"] == 39

    def test_available_is_false_while_the_runtime_is_down(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        app.state.chat_runtime = ChatRuntime(
            app, model_factory=lambda p: ProbedModel([False]), tools=StubTools()
        )
        sign_in()
        set_toggle(session_factory, "on")

        assert client.get(CONFIG).json()["available"] is False


def test_an_unknown_chat_path_is_a_json_404_not_the_web_app(client: TestClient) -> None:
    response = client.get("/api/v1/me/chat/nope")
    assert response.status_code == 404
    assert "text/html" not in response.headers.get("content-type", "")
