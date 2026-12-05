"""Shared setup for the chat feedback, admin and metrics tests."""

from __future__ import annotations

import datetime as dt

from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from turn_fakes import StubTools, card, listing

from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.chat.runtime import ChatRuntime
from eifo_api.routers.chat import CHAT_TOGGLE
from eifo_core.models import ChatConversation, ChatTurn, FeatureToggle, User
from eifo_core.types import utcnow

#: Text that must never reach an administrator.
SECRET_MESSAGE = "zebra-secret-message"
SECRET_REPLY = "giraffe-secret-reply"


def set_toggle(factory: sessionmaker[Session], state: str = "on") -> None:
    with factory() as session:
        row = session.get(FeatureToggle, CHAT_TOGGLE)
        if row is None:
            session.add(FeatureToggle(name=CHAT_TOGGLE, state=state))
        else:
            row.state = state
        session.commit()


def install(app: FastAPI, model: FakeChatModel) -> ChatRuntime:
    stub = StubTools({"search_titles": listing(card(1, "Fauda"))})
    runtime = ChatRuntime(app, model_factory=lambda profile: model, tools=stub)
    app.state.chat_runtime = runtime
    return runtime


def user_id(factory: sessionmaker[Session], email: str) -> int:
    with factory() as session:
        return session.scalars(select(User).where(User.email == email)).one().id


def seed_turn(
    factory: sessionmaker[Session],
    owner: int,
    *,
    outcome: str = "answered",
    ms_first_cards: int | None = 1000,
    ms_done: int | None = 2000,
    ms_queued: int | None = 0,
    feedback: str | None = None,
    created_at: dt.datetime | None = None,
) -> int:
    with factory() as session:
        now = created_at or utcnow()
        conversation = ChatConversation(user_id=owner, created_at=now, last_turn_at=now)
        session.add(conversation)
        session.flush()
        turn = ChatTurn(
            conversation_id=conversation.id,
            user_id=owner,
            created_at=now,
            message=SECRET_MESSAGE,
            reply=SECRET_REPLY,
            outcome=outcome,
            profile_key="local",
            ms_first_cards=ms_first_cards,
            ms_done=ms_done,
            ms_queued=ms_queued,
            feedback=feedback,
        )
        session.add(turn)
        session.commit()
        return turn.id
