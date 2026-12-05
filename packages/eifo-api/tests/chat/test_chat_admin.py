"""/admin/chat: aggregates and the quota override, never text."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from chat_admin_support import (
    SECRET_MESSAGE,
    SECRET_REPLY,
    install,
    seed_turn,
    set_toggle,
    user_id,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import MakeAdmin, SignIn
from providers import GOOGLE_EMAIL
from sqlalchemy.orm import Session, sessionmaker

from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.routers.admin_chat import percentile
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import MemberRole
from eifo_core.models import Member, User
from eifo_core.types import utcnow

OVERVIEW = "/api/v1/admin/chat/overview"
MEMBERS = "/api/v1/admin/chat/members"
TURNS = "/api/v1/me/chat/turns"


@pytest.fixture(autouse=True)
def _member(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        session.add(Member(email=GOOGLE_EMAIL, role=MemberRole.MEMBER))
        session.commit()


def quota_url(uid: int) -> str:
    return f"/api/v1/admin/chat/members/{uid}/quota"


def test_percentile() -> None:
    assert percentile([], 0.5) is None
    assert percentile([1, 2, 3, 4], 0.5) == 2
    assert percentile([1, 2, 3, 4], 0.95) == 4


def test_a_non_admin_gets_nothing(
    client: TestClient, session_factory: sessionmaker[Session], sign_in: SignIn
) -> None:
    csrf = sign_in()
    set_toggle(session_factory)
    # Administrator routes answer as if they were not there.
    assert client.get(OVERVIEW).status_code == 404
    assert client.get(MEMBERS).status_code == 404
    put = client.put(quota_url(1), json={"quota": 0}, headers={CSRF_HEADER: csrf})
    assert put.status_code == 404


def test_off_toggle_is_404_and_unknown_paths_too(
    client: TestClient,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
    make_admin: MakeAdmin,
) -> None:
    sign_in()
    make_admin()
    assert client.get(OVERVIEW).status_code == 404
    set_toggle(session_factory)
    assert client.get("/api/v1/admin/chat/x").status_code == 404


def test_the_overview_aggregates_and_holds_no_text(
    client: TestClient,
    app: FastAPI,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
    make_admin: MakeAdmin,
) -> None:
    install(app, FakeChatModel([]))
    sign_in()
    make_admin()
    set_toggle(session_factory)
    me = user_id(session_factory, GOOGLE_EMAIL)
    for done in (1000, 2000, 3000, 4000):
        seed_turn(session_factory, me, ms_done=done, ms_first_cards=done // 2, feedback="up")
    seed_turn(session_factory, me, outcome="failed", ms_done=500, feedback="down")
    seed_turn(session_factory, me, outcome="busy", ms_done=None, ms_first_cards=None)
    seed_turn(
        session_factory, me, created_at=utcnow() - dt.timedelta(days=60)
    )  # outside the window

    response = client.get(OVERVIEW, params={"days": 14})

    assert response.status_code == 200
    body = response.json()
    assert body["turns"] == 6
    assert body["profile"] == "local"
    assert sum(sum(d["outcomes"].values()) for d in body["per_day"]) == 6
    assert body["per_day"][-1]["outcomes"] == {"answered": 4, "failed": 1, "busy": 1}
    # busy turns never ran the model, so they are not in the timings.
    assert body["done_seconds"]["count"] == 5
    assert body["done_seconds"]["p50"] == 2.0
    assert body["done_seconds"]["p95"] == 4.0
    assert body["feedback"] == {"up": 4, "down": 1, "up_rate": 0.8}
    assert "queue_waiting" in body
    assert SECRET_MESSAGE not in response.text
    assert SECRET_REPLY not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_no_admin_route_returns_a_conversation(
    client: TestClient,
    app: FastAPI,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
    make_admin: MakeAdmin,
) -> None:
    install(app, FakeChatModel([]))
    sign_in()
    make_admin()
    set_toggle(session_factory)
    me = user_id(session_factory, GOOGLE_EMAIL)
    seed_turn(session_factory, me)
    for path in (OVERVIEW, MEMBERS):
        text = client.get(path).text
        assert SECRET_MESSAGE not in text
        assert SECRET_REPLY not in text


def test_quota_zero_blocks_and_null_resets(
    client: TestClient,
    app: FastAPI,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
    make_admin: MakeAdmin,
) -> None:
    install(app, FakeChatModel([]))
    csrf = sign_in()
    set_toggle(session_factory)
    me = user_id(session_factory, GOOGLE_EMAIL)
    with session_factory() as session:
        other = User(auth_provider="google", auth_subject="o", display_name="O", email="o@e.co")
        session.add(other)
        session.add(Member(email="o@e.co", role=MemberRole.MEMBER))
        session.commit()
        other_id = other.id

    # Not an administrator yet: the account blocks itself through its own override.
    with session_factory() as session:
        user = session.get(User, me)
        assert user is not None
        user.chat_quota_override = 0
        session.commit()
    blocked = client.post(TURNS, json={"message": "hi"}, headers={CSRF_HEADER: csrf})
    assert blocked.status_code == 403

    make_admin()
    listed: list[dict[str, Any]] = client.get(MEMBERS).json()
    assert {m["email"]: m["override"] for m in listed}[GOOGLE_EMAIL] == 0

    put = client.put(quota_url(me), json={"quota": None}, headers={CSRF_HEADER: csrf})
    assert put.status_code == 200
    assert put.json()["override"] is None
    assert put.json()["quota"] > 0

    put = client.put(quota_url(other_id), json={"quota": 0}, headers={CSRF_HEADER: csrf})
    assert put.json() == {
        "user_id": other_id,
        "email": "o@e.co",
        "override": 0,
        "quota": 0,
        "turns_today": 0,
    }


def test_quota_validation(
    client: TestClient,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
    make_admin: MakeAdmin,
) -> None:
    csrf = sign_in()
    make_admin()
    set_toggle(session_factory)
    me = user_id(session_factory, GOOGLE_EMAIL)
    headers = {CSRF_HEADER: csrf}
    assert client.put(quota_url(99999), json={"quota": 3}, headers=headers).status_code == 404
    assert client.put(quota_url(me), json={"quota": -1}, headers=headers).status_code == 422
    assert client.put(quota_url(me), json={"quota": 10**9}, headers=headers).status_code == 422
    assert client.put(quota_url(me), json={"quota": 3}).status_code == 403
