"""POST /me/chat/turns/{id}/feedback."""

from __future__ import annotations

import pytest
from chat_admin_support import install, seed_turn, set_toggle, user_id
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from providers import GOOGLE_EMAIL
from sqlalchemy.orm import Session, sessionmaker

from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import MemberRole
from eifo_core.models import ChatTurn, Member, User


@pytest.fixture(autouse=True)
def _member(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        session.add(Member(email=GOOGLE_EMAIL, role=MemberRole.MEMBER))
        session.commit()


def url(turn_id: int) -> str:
    return f"/api/v1/me/chat/turns/{turn_id}/feedback"


def stored(factory: sessionmaker[Session], turn_id: int) -> str | None:
    with factory() as session:
        turn = session.get(ChatTurn, turn_id)
        assert turn is not None
        return turn.feedback


def test_up_and_down_are_stored_and_a_repeat_replaces(
    client: TestClient, app: FastAPI, session_factory: sessionmaker[Session], sign_in: SignIn
) -> None:
    install(app, FakeChatModel([]))
    csrf = sign_in()
    set_toggle(session_factory)
    turn = seed_turn(session_factory, user_id(session_factory, GOOGLE_EMAIL))

    up = client.post(url(turn), json={"value": "up"}, headers={CSRF_HEADER: csrf})
    assert up.status_code == 204
    assert stored(session_factory, turn) == "up"
    down = client.post(url(turn), json={"value": "down"}, headers={CSRF_HEADER: csrf})
    assert down.status_code == 204
    assert stored(session_factory, turn) == "down"


def test_another_members_turn_is_404(
    client: TestClient, app: FastAPI, session_factory: sessionmaker[Session], sign_in: SignIn
) -> None:
    install(app, FakeChatModel([]))
    csrf = sign_in()
    set_toggle(session_factory)
    with session_factory() as session:
        other = User(auth_provider="google", auth_subject="x", display_name="X", email="x@e.co")
        session.add(other)
        session.commit()
        other_id = other.id
    turn = seed_turn(session_factory, other_id)

    response = client.post(url(turn), json={"value": "up"}, headers={CSRF_HEADER: csrf})

    assert response.status_code == 404
    assert stored(session_factory, turn) is None


def test_an_unknown_turn_is_404(
    client: TestClient, session_factory: sessionmaker[Session], sign_in: SignIn
) -> None:
    csrf = sign_in()
    set_toggle(session_factory)
    response = client.post(url(9999), json={"value": "up"}, headers={CSRF_HEADER: csrf})
    assert response.status_code == 404


def test_it_needs_the_csrf_token(
    client: TestClient, session_factory: sessionmaker[Session], sign_in: SignIn
) -> None:
    sign_in()
    set_toggle(session_factory)
    turn = seed_turn(session_factory, user_id(session_factory, GOOGLE_EMAIL))
    assert client.post(url(turn), json={"value": "up"}).status_code == 403
    assert stored(session_factory, turn) is None


def test_the_toggle_off_is_404(
    client: TestClient, session_factory: sessionmaker[Session], sign_in: SignIn
) -> None:
    csrf = sign_in()
    turn = seed_turn(session_factory, user_id(session_factory, GOOGLE_EMAIL))
    response = client.post(url(turn), json={"value": "up"}, headers={CSRF_HEADER: csrf})
    assert response.status_code == 404


@pytest.mark.parametrize("value", ["sideways", "", "UP"])
def test_a_bad_value_is_422(
    client: TestClient, session_factory: sessionmaker[Session], sign_in: SignIn, value: str
) -> None:
    csrf = sign_in()
    set_toggle(session_factory)
    turn = seed_turn(session_factory, user_id(session_factory, GOOGLE_EMAIL))
    response = client.post(url(turn), json={"value": value}, headers={CSRF_HEADER: csrf})
    assert response.status_code == 422
