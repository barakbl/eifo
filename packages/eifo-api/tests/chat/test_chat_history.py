"""History, replay, delete and the first-use notice over HTTP."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from test_chat_router import install, set_toggle
from turn_fakes import new_member

from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.chat.store import append_turn
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import TitleKind
from eifo_core.models import ChatConversation, ChatTurn, Title, User
from eifo_core.types import utcnow

LIST = "/api/v1/me/chat/conversations"
CONFIG = "/api/v1/me/chat/config"
NOTICE = "/api/v1/me/chat/notice"


@pytest.fixture
def me(
    client: TestClient, app: FastAPI, session_factory: sessionmaker[Session], sign_in: SignIn
) -> tuple[str, int]:
    """A signed-in member with the toggle on: ``(csrf, user_id)``."""
    install(app, FakeChatModel([]))
    csrf = sign_in()
    set_toggle(session_factory, "on")
    with session_factory() as session:
        user_id = session.scalars(select(User.id).order_by(User.id)).first()
    assert user_id is not None
    return csrf, user_id


def add_conversation(
    factory: sessionmaker[Session],
    user_id: int,
    message: str,
    *,
    at: dt.datetime | None = None,
    result_ids: list[int] | None = None,
) -> int:
    moment = at or utcnow()
    with factory() as session:
        conversation = ChatConversation(user_id=user_id, created_at=moment, last_turn_at=moment)
        session.add(conversation)
        session.commit()
        append_turn(
            session,
            conversation,
            now=moment,
            message=message,
            reply="ok",
            result_ids=result_ids or [],
        )
        return conversation.id


def add_title(factory: sessionmaker[Session], name: str) -> int:
    with factory() as session:
        title = Title(type=TitleKind.MOVIE, name_en=name, year=2020)
        session.add(title)
        session.commit()
        return title.id


def turn_count(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return session.scalar(select(func.count()).select_from(ChatTurn)) or 0


class TestList:
    def test_newest_first_and_only_mine(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        _, uid = me
        old = utcnow() - dt.timedelta(days=2)
        first = add_conversation(session_factory, uid, "older", at=old)
        second = add_conversation(session_factory, uid, "newer")
        other_user, _ = new_member(session_factory, "other")
        add_conversation(session_factory, other_user, "not yours")

        response = client.get(LIST)

        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert [c["id"] for c in body] == [second, first]
        assert [c["title"] for c in body] == ["newer", "older"]

    def test_anonymous_is_401_and_toggle_off_is_404(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([]))
        set_toggle(session_factory, "on")
        assert client.get(LIST).status_code == 401
        sign_in()
        set_toggle(session_factory, "off")
        assert client.get(LIST).status_code == 404
        assert client.get(f"{LIST}/1").status_code == 404
        assert client.get(CONFIG).status_code == 404


class TestReplay:
    def test_cards_come_from_the_stored_ids_in_order(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        _, uid = me
        a = add_title(session_factory, "Alpha")
        b = add_title(session_factory, "Beta")
        gone = 99999
        cid = add_conversation(session_factory, uid, "first", result_ids=[b, gone, a])
        with session_factory() as session:
            conversation = session.get(ChatConversation, cid)
            assert conversation is not None
            append_turn(session, conversation, message="second", reply="r2", result_ids=[])

        response = client.get(f"{LIST}/{cid}")

        assert response.status_code == 200
        body = response.json()
        assert [t["message"] for t in body["turns"]] == ["first", "second"]
        assert [card["id"] for card in body["turns"][0]["cards"]] == [b, a]
        assert body["turns"][1]["cards"] == []
        assert body["locked"] is False

    def test_somebody_elses_conversation_is_404(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        other, _ = new_member(session_factory, "other")
        theirs = add_conversation(session_factory, other, "private")
        assert client.get(f"{LIST}/{theirs}").status_code == 404
        assert client.get(f"{LIST}/424242").status_code == 404


class TestDelete:
    def test_delete_one_is_immediate(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        csrf, uid = me
        cid = add_conversation(session_factory, uid, "bye")
        keep = add_conversation(session_factory, uid, "stay")

        response = client.delete(f"{LIST}/{cid}", headers={CSRF_HEADER: csrf})

        assert response.status_code == 204
        assert [c["id"] for c in client.get(LIST).json()] == [keep]
        assert client.get(f"{LIST}/{cid}").status_code == 404
        with session_factory() as session:
            rows = session.scalars(select(ChatTurn.conversation_id)).all()
        assert rows == [keep]

    def test_delete_all_touches_only_mine(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        csrf, uid = me
        add_conversation(session_factory, uid, "one")
        add_conversation(session_factory, uid, "two")
        other, _ = new_member(session_factory, "other")
        theirs = add_conversation(session_factory, other, "theirs")

        response = client.delete(LIST, headers={CSRF_HEADER: csrf})

        assert response.json() == {"deleted": 2}
        assert client.get(LIST).json() == []
        with session_factory() as session:
            assert session.get(ChatConversation, theirs) is not None
        assert turn_count(session_factory) == 1

    def test_cannot_delete_somebody_elses(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        csrf, _ = me
        other, _ = new_member(session_factory, "other")
        theirs = add_conversation(session_factory, other, "theirs")

        response = client.delete(f"{LIST}/{theirs}", headers={CSRF_HEADER: csrf})

        assert response.status_code == 404
        with session_factory() as session:
            assert session.get(ChatConversation, theirs) is not None

    def test_csrf_is_required(
        self, client: TestClient, session_factory: sessionmaker[Session], me: tuple[str, int]
    ) -> None:
        _, uid = me
        cid = add_conversation(session_factory, uid, "x")
        assert client.delete(f"{LIST}/{cid}").status_code == 403
        assert client.delete(LIST).status_code == 403
        assert client.post(NOTICE).status_code == 403
        assert len(client.get(LIST).json()) == 1


class TestNotice:
    def test_shows_once_per_profile(
        self, client: TestClient, app: FastAPI, me: tuple[str, int]
    ) -> None:
        csrf, _ = me
        first = client.get(CONFIG, params={"lang": "en"}).json()["notice"]
        assert first["seen"] is False
        assert "Eifo's own server" in first["text"]
        assert "30 days" in first["text"]

        assert client.post(NOTICE, headers={CSRF_HEADER: csrf}).status_code == 204
        assert client.post(NOTICE, headers={CSRF_HEADER: csrf}).status_code == 204
        assert client.get(CONFIG).json()["notice"]["seen"] is True

        app.state.settings.chat.profiles["local"].model = "another-model"
        changed = client.get(CONFIG).json()["notice"]
        assert changed["seen"] is False
        assert changed["key"] != first["key"]

    def test_hebrew_and_header_language(self, client: TestClient, me: tuple[str, int]) -> None:
        he = client.get(CONFIG, params={"lang": "he"}).json()["notice"]["text"]
        assert "איפה" in he
        via_header = client.get(CONFIG, headers={"Accept-Language": "he-IL"}).json()["notice"]
        assert via_header["text"] == he

    def test_a_paid_profile_names_its_provider_and_custom_text_wins(
        self, client: TestClient, app: FastAPI, me: tuple[str, int]
    ) -> None:
        profile = app.state.settings.chat.profiles["local"]
        profile.provider = "Anthropic"
        paid = client.get(CONFIG, params={"lang": "en"}).json()["notice"]
        assert "Anthropic" in paid["text"]
        assert "Eifo's own server" not in paid["text"]

        profile.notice_en = "Custom words."
        assert client.get(CONFIG, params={"lang": "en"}).json()["notice"]["text"] == "Custom words."

    def test_unknown_chat_path_stays_404(self, client: TestClient, me: tuple[str, int]) -> None:
        assert client.get("/api/v1/me/chat/conversations/x/y").status_code == 404
