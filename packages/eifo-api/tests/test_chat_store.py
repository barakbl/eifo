"""Chat storage: conversations, turns, usage, the 30-day purge and account deletion."""

from __future__ import annotations

import datetime as dt
import logging

import pytest
from fastapi.testclient import TestClient
from helpers import SignIn
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from eifo_api.chat import store
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import AuthProvider
from eifo_core.models import ChatConversation, ChatTurn, ChatUsageDay, User

NOW = dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.UTC)


def _user(session: Session, subject: str) -> int:
    user = User(auth_provider=AuthProvider.GOOGLE, auth_subject=subject, display_name=subject)
    session.add(user)
    session.commit()
    return user.id


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Session:
    with session_factory() as session:
        yield session  # type: ignore[misc]


@pytest.fixture
def alice(db: Session) -> int:
    return _user(db, "alice")


@pytest.fixture
def bob(db: Session) -> int:
    return _user(db, "bob")


def _count(db: Session, model: type) -> int:
    return db.scalar(select(func.count()).select_from(model)) or 0


class TestConversations:
    def test_creates_then_continues(self, db: Session, alice: int) -> None:
        first = store.create_or_continue(db, alice, now=NOW)
        again = store.create_or_continue(db, alice, first.id, now=NOW)

        assert again.id == first.id
        assert first.user_id == alice

    def test_an_unknown_id_is_refused(self, db: Session, alice: int) -> None:
        with pytest.raises(store.ConversationNotFound):
            store.create_or_continue(db, alice, 999)

    def test_a_locked_conversation_takes_no_more_turns(self, db: Session, alice: int) -> None:
        conversation = store.create_or_continue(db, alice, now=NOW)
        conversation.locked = True
        db.commit()

        with pytest.raises(store.ConversationLocked):
            store.create_or_continue(db, alice, conversation.id)

    def test_append_turn_bumps_the_last_turn_and_names_the_conversation(
        self, db: Session, alice: int
    ) -> None:
        conversation = store.create_or_continue(db, alice, now=NOW)
        later = NOW + dt.timedelta(hours=2)

        turn = store.append_turn(
            db, conversation, now=later, message="  something   funny\nplease ", reply="ok"
        )
        store.append_turn(db, conversation, now=later, message="second", reply="ok")

        assert conversation.last_turn_at == later
        assert conversation.title == "something funny please"
        assert turn.user_id == alice
        assert turn.tool_calls == []

    def test_a_long_first_message_gives_a_bounded_title(self, db: Session, alice: int) -> None:
        conversation = store.create_or_continue(db, alice, now=NOW)

        store.append_turn(db, conversation, message="x" * 1000)

        assert len(conversation.title) == store.TITLE_MAX_LENGTH

    def test_list_is_newest_first(self, db: Session, alice: int) -> None:
        old = store.create_or_continue(db, alice, now=NOW)
        new = store.create_or_continue(db, alice, now=NOW)
        store.append_turn(db, old, now=NOW + dt.timedelta(minutes=1), message="a")

        assert [c.id for c in store.list_conversations(db, alice)] == [old.id, new.id]

    def test_replay_returns_turns_in_order(self, db: Session, alice: int) -> None:
        conversation = store.create_or_continue(db, alice, now=NOW)
        for text in ("one", "two", "three"):
            store.append_turn(db, conversation, now=NOW, message=text, reply=text.upper())

        turns = store.replay(db, alice, conversation.id)

        assert [t.message for t in turns] == ["one", "two", "three"]


class TestOneMemberCannotReachAnothers:
    def _bobs(self, db: Session, bob: int) -> int:
        conversation = store.create_or_continue(db, bob, now=NOW)
        store.append_turn(db, conversation, now=NOW, message="secret", reply="secret")
        return conversation.id

    def test_replay_continue_and_delete_all_refuse(self, db: Session, alice: int, bob: int) -> None:
        theirs = self._bobs(db, bob)

        with pytest.raises(store.ConversationNotFound):
            store.replay(db, alice, theirs)
        with pytest.raises(store.ConversationNotFound):
            store.create_or_continue(db, alice, theirs)
        assert store.delete_conversation(db, alice, theirs) is False
        assert store.list_conversations(db, alice) == []
        assert store.delete_all(db, alice) == 0

        assert len(store.replay(db, bob, theirs)) == 1

    def test_another_member_looks_the_same_as_a_missing_conversation(
        self, db: Session, alice: int, bob: int
    ) -> None:
        theirs = self._bobs(db, bob)

        with pytest.raises(store.ConversationNotFound) as foreign:
            store.replay(db, alice, theirs)
        with pytest.raises(store.ConversationNotFound) as missing:
            store.replay(db, alice, theirs + 100)

        assert type(foreign.value) is type(missing.value)


class TestDeleting:
    def test_delete_one_takes_its_turns(self, db: Session, alice: int) -> None:
        conversation = store.create_or_continue(db, alice, now=NOW)
        store.append_turn(db, conversation, now=NOW, message="a")
        other = store.create_or_continue(db, alice, now=NOW)
        store.append_turn(db, other, now=NOW, message="b")

        assert store.delete_conversation(db, alice, conversation.id) is True

        assert [c.id for c in store.list_conversations(db, alice)] == [other.id]
        assert _count(db, ChatTurn) == 1

    def test_delete_all_is_scoped_to_the_member(self, db: Session, alice: int, bob: int) -> None:
        for user in (alice, alice, bob):
            store.append_turn(db, store.create_or_continue(db, user, now=NOW), message="m")

        assert store.delete_all(db, alice) == 2

        assert _count(db, ChatConversation) == 1
        assert _count(db, ChatTurn) == 1
        assert len(store.list_conversations(db, bob)) == 1


class TestUsage:
    def test_the_day_accumulates(self, db: Session, alice: int) -> None:
        store.record_usage(db, alice, turns=1, cost_micro_usd=500, now=NOW)
        row = store.record_usage(db, alice, turns=1, declines=1, cost_micro_usd=250, now=NOW)

        assert (row.turns, row.declines, row.cost_micro_usd) == (2, 1, 750)
        assert _count(db, ChatUsageDay) == 1

    def test_a_day_is_a_jerusalem_day(self, db: Session, alice: int) -> None:
        """22:30 UTC on 4 December is already 5 December in Israel (UTC+2)."""
        late = dt.datetime(2026, 12, 4, 22, 30, tzinfo=dt.UTC)

        row = store.record_usage(db, alice, turns=1, now=late)

        assert row.day == dt.date(2026, 12, 5)

    def test_summer_time_moves_the_boundary(self) -> None:
        """21:30 UTC in July is already the next day in Israel (UTC+3)."""
        assert store.jerusalem_day(dt.datetime(2026, 7, 1, 21, 30, tzinfo=dt.UTC)) == dt.date(
            2026, 7, 2
        )
        assert store.jerusalem_day(dt.datetime(2026, 12, 1, 21, 30, tzinfo=dt.UTC)) == dt.date(
            2026, 12, 1
        )

    def test_a_naive_time_is_read_as_utc(self) -> None:
        assert store.jerusalem_day(dt.datetime(2026, 12, 4, 22, 30)) == dt.date(2026, 12, 5)

    def test_days_and_members_are_separate_rows(self, db: Session, alice: int, bob: int) -> None:
        store.record_usage(db, alice, turns=1, now=NOW)
        store.record_usage(db, alice, turns=1, now=NOW + dt.timedelta(days=1))
        store.record_usage(db, bob, turns=1, now=NOW)

        assert _count(db, ChatUsageDay) == 3
        today = store.usage_for_day(db, alice, now=NOW)
        assert today is not None
        assert today.turns == 1
        assert store.usage_for_day(db, bob, now=NOW + dt.timedelta(days=5)) is None


class TestPurge:
    def _aged(self, db: Session, user: int, days: int) -> int:
        then = NOW - dt.timedelta(days=days)
        conversation = store.create_or_continue(db, user, now=then)
        store.append_turn(db, conversation, now=then, message="m", reply="r")
        return conversation.id

    def test_keeps_a_conversation_at_29_days_and_deletes_it_at_31(
        self, db: Session, alice: int
    ) -> None:
        young = self._aged(db, alice, 29)
        old = self._aged(db, alice, 31)

        assert store.purge_expired(db, now=NOW) == 1

        assert [c.id for c in store.list_conversations(db, alice)] == [young]
        assert db.get(ChatConversation, old) is None
        assert _count(db, ChatTurn) == 1

    def test_a_new_turn_keeps_an_old_conversation_alive(self, db: Session, alice: int) -> None:
        conversation = store.create_or_continue(db, alice, now=NOW - dt.timedelta(days=40))
        store.append_turn(db, conversation, now=NOW - dt.timedelta(days=2), message="m")

        assert store.purge_expired(db, now=NOW) == 0

    def test_nothing_to_purge(self, db: Session) -> None:
        assert store.purge_expired(db, now=NOW) == 0

    def test_purge_runs_at_startup(
        self, session_factory: sessionmaker[Session], client: TestClient
    ) -> None:
        """The app's lifespan purges once; ``client`` has already started it."""
        with session_factory() as session:
            assert store.purge_expired(session) == 0


class TestPrivacy:
    def test_no_message_text_reaches_the_logs(
        self, db: Session, alice: int, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)

        conversation = store.create_or_continue(db, alice, now=NOW)
        store.append_turn(db, conversation, now=NOW, message="MESSAGE-SECRET", reply="REPLY-SECRET")
        store.record_usage(db, alice, turns=1, now=NOW)
        store.replay(db, alice, conversation.id)
        store.delete_conversation(db, alice, conversation.id)
        self_aged = store.create_or_continue(db, alice, now=NOW - dt.timedelta(days=40))
        store.append_turn(db, self_aged, now=NOW - dt.timedelta(days=40), message="MESSAGE-SECRET")
        store.purge_expired(db, now=NOW)
        store.delete_all(db, alice)

        text = caplog.text
        assert "MESSAGE-SECRET" not in text
        assert "REPLY-SECRET" not in text
        assert any(r.name == "eifo.api.chat" for r in caplog.records)


class TestAccountDeletion:
    def test_delete_me_removes_every_chat_row_of_that_member_only(
        self,
        client: TestClient,
        sign_in: SignIn,
        session_factory: sessionmaker[Session],
    ) -> None:
        csrf = sign_in()
        with session_factory() as session:
            me = session.scalars(select(User)).one().id
            other = _user(session, "someone-else")
            for user in (me, other):
                conversation = store.create_or_continue(session, user, now=NOW)
                store.append_turn(session, conversation, now=NOW, message="m", reply="r")
                store.record_usage(session, user, turns=1, now=NOW)
            me_user = session.get(User, me)
            assert me_user is not None
            me_user.chat_quota_override = 0
            session.commit()

        assert client.delete("/api/v1/me", headers={CSRF_HEADER: csrf}).status_code == 204

        with session_factory() as session:
            for model in (ChatConversation, ChatTurn, ChatUsageDay):
                owners = set(session.scalars(select(model.user_id)))
                assert owners == {other}, model
