"""The gates before a chat turn streams: who, how often, how big, the budget."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from providers import GOOGLE_EMAIL
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_chat_router import CONFIG, TURNS, frames, install, post, search_turn, set_toggle

from eifo_api.chat import budget, gates, store
from eifo_api.chat.messages import TextDelta
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.profiles import make_profile
from eifo_api.chat.wording import DECLINES
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import MemberRole
from eifo_core.models import ChatConversation, ChatTurn, ChatUsageDay, Member, User
from eifo_core.settings import ChatPrice, ChatProfile

UTC = dt.UTC


def decline() -> Turn:
    return Turn((TextDelta(f'"{DECLINES["en"]}"'),))


class Env:
    """A signed-in, toggled-on member and the handles tests poke at."""

    def __init__(
        self,
        client: TestClient,
        app: FastAPI,
        factory: sessionmaker[Session],
        csrf: str,
    ) -> None:
        self.client = client
        self.app = app
        self.factory = factory
        self.csrf = csrf

    def post(self, **body: Any) -> Any:
        return post(self.client, self.csrf, **body)

    @property
    def user_id(self) -> int:
        with self.factory() as session:
            return session.scalars(select(User.id)).one()

    def use(self, *, turns: int = 0, declines: int = 0, day: dt.date | None = None) -> None:
        with self.factory() as session:
            session.add(
                ChatUsageDay(
                    user_id=self.user_id,
                    day=day or store.jerusalem_day(),
                    turns=turns,
                    declines=declines,
                )
            )
            session.commit()


@pytest.fixture
def env(
    client: TestClient,
    app: FastAPI,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
) -> Env:
    with session_factory() as session:
        session.add(Member(email=GOOGLE_EMAIL, role=MemberRole.MEMBER))
        session.commit()
    csrf = sign_in()
    set_toggle(session_factory, "on")
    return Env(client, app, session_factory, csrf)


def freeze(monkeypatch: pytest.MonkeyPatch, moment: dt.datetime) -> None:
    monkeypatch.setattr("eifo_api.routers.chat.utcnow", lambda: moment)


class TestWho:
    def test_a_signed_in_stranger_is_403(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: sessionmaker[Session],
        sign_in: SignIn,
    ) -> None:
        install(app, FakeChatModel([search_turn()]))
        csrf = sign_in()  # an open instance lets anybody in, but only members chat
        set_toggle(session_factory, "on")

        assert post(client, csrf, message="hi").status_code == 403

    def test_an_administrator_needs_no_row(self, env: Env, make_admin: Callable[[], None]) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        with env.factory() as session:
            session.delete(session.get(Member, GOOGLE_EMAIL))
            session.commit()
        make_admin()

        assert env.post(message="hi").status_code == 200

    def test_an_api_token_is_403(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        made = env.client.post(
            "/api/v1/me/tokens",
            json={"name": "script", "scope": "full"},
            headers={CSRF_HEADER: env.csrf},
        )
        secret = made.json()["token"]
        other = TestClient(env.app, base_url="https://testserver")

        response = other.post(
            TURNS, json={"message": "hi"}, headers={"Authorization": f"Bearer {secret}"}
        )

        assert response.status_code == 403

    def test_the_csrf_token_is_required(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        assert env.client.post(TURNS, json={"message": "hi"}).status_code == 403
        wrong = {CSRF_HEADER: "nope"}
        assert env.client.post(TURNS, json={"message": "hi"}, headers=wrong).status_code == 403


class TestSize:
    def test_500_characters_pass_and_501_do_not(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        assert env.post(message="x" * 501).status_code == 400
        assert env.post(message="x" * 500).status_code == 200

    def test_a_refused_message_leaves_no_conversation_behind(self, env: Env) -> None:
        install(env.app, FakeChatModel([]))
        env.post(message="x" * 501)
        with env.factory() as session:
            assert session.scalars(select(ChatConversation)).first() is None

    def test_a_conversation_holds_thirty_turns(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn(), search_turn()]))
        conversation = frames(env.post(message="one"))[0][1]["conversation_id"]
        with env.factory() as session:
            row = session.get(ChatConversation, conversation)
            assert row is not None
            for _ in range(28):
                store.append_turn(session, row, message="m", outcome="answered")
            assert len(session.scalars(select(ChatTurn)).all()) == 29

        assert env.post(message="thirtieth", conversation_id=conversation).status_code == 200
        full = env.post(message="thirty-first", conversation_id=conversation)

        assert full.status_code == 409


class TestQuota:
    def test_forty_turns_a_day_then_429_until_midnight(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        env.use(turns=39)
        assert env.post(message="the 40th").status_code == 200

        over = env.post(message="the 41st")

        assert over.status_code == 429
        assert 1 <= int(over.headers["retry-after"]) <= 86_400

    @pytest.mark.parametrize(
        ("moment", "allowed", "wait"),
        [
            # Summer (UTC+3): midnight is 21:00 UTC.
            (dt.datetime(2026, 7, 1, 20, 59, tzinfo=UTC), False, 60),
            (dt.datetime(2026, 7, 1, 21, 0, tzinfo=UTC), True, 0),
            # Winter (UTC+2): midnight is 22:00 UTC.
            (dt.datetime(2026, 12, 1, 21, 59, tzinfo=UTC), False, 60),
            (dt.datetime(2026, 12, 1, 22, 0, tzinfo=UTC), True, 0),
        ],
    )
    def test_the_day_resets_at_midnight_in_israel(
        self,
        env: Env,
        monkeypatch: pytest.MonkeyPatch,
        moment: dt.datetime,
        allowed: bool,
        wait: int,
    ) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        freeze(monkeypatch, moment)
        # Used up on the Jerusalem day that the moment before midnight belongs to.
        env.use(turns=40, day=store.jerusalem_day(moment - dt.timedelta(minutes=1)))

        response = env.post(message="hi")

        assert (response.status_code == 200) is allowed
        if not allowed:
            assert response.status_code == 429
            assert response.headers["retry-after"] == str(wait)

    def test_a_declined_turn_counts_double(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn(), search_turn()]))
        env.use(turns=19, declines=19)  # 38 used
        assert env.post(message="39th").status_code == 200
        assert env.post(message="40th").status_code == 200
        assert env.post(message="41st").status_code == 429

    def test_declines_use_up_the_day_sooner(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        env.use(turns=20, declines=20)
        assert env.post(message="hi").status_code == 429

    def test_admins_get_160(self, env: Env, make_admin: Callable[[], None]) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        env.use(turns=100)
        assert env.post(message="hi").status_code == 429
        make_admin()
        assert env.post(message="hi").status_code == 200
        with env.factory() as session:
            usage = store.usage_for_day(session, env.user_id)
            assert usage is not None
            usage.turns = 160
            session.commit()
        assert env.post(message="hi").status_code == 429

    def test_a_member_override_applies_and_zero_blocks(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn(), search_turn()]))
        env.use(turns=4)
        with env.factory() as session:
            user = session.get(User, env.user_id)
            assert user is not None
            user.chat_quota_override = 5
            session.commit()
        assert env.post(message="fifth").status_code == 200
        assert env.post(message="sixth").status_code == 429
        assert env.client.get(CONFIG).json()["turns_left"] == 0

        with env.factory() as session:
            user = session.get(User, env.user_id)
            assert user is not None
            user.chat_quota_override = 0
            session.commit()
        blocked = env.post(message="hi")
        assert blocked.status_code == 403
        assert env.client.get(CONFIG).json()["turns_left"] == 0

    def test_a_refused_turn_is_not_counted(self, env: Env) -> None:
        install(env.app, FakeChatModel([]))
        env.use(turns=40)
        env.post(message="hi")
        with env.factory() as session:
            usage = store.usage_for_day(session, env.user_id)
            assert usage is not None
            assert usage.turns == 40


class TestDeclines:
    def test_three_in_a_row_lock_the_conversation(self, env: Env) -> None:
        install(env.app, FakeChatModel([decline(), decline(), decline()]))
        conversation = frames(env.post(message="one"))[0][1]["conversation_id"]
        for _ in range(2):
            response = env.post(message="write my cover letter", conversation_id=conversation)
            assert response.status_code == 200

        with env.factory() as session:
            row = session.get(ChatConversation, conversation)
            assert row is not None
            assert row.locked
        assert env.post(message="more", conversation_id=conversation).status_code == 409
        assert env.post(message="fresh").status_code == 200  # a new conversation is fine

    def test_an_answer_in_between_resets_the_streak(self, env: Env) -> None:
        install(
            env.app,
            FakeChatModel([decline(), decline(), search_turn(), decline(), decline()]),
        )
        conversation = frames(env.post(message="1"))[0][1]["conversation_id"]
        for n in range(4):
            assert env.post(message=str(n), conversation_id=conversation).status_code == 200

        with env.factory() as session:
            row = session.get(ChatConversation, conversation)
            assert row is not None
            assert not row.locked

    def test_busy_turns_do_not_break_the_streak_or_fill_the_conversation(self, env: Env) -> None:
        with env.factory() as session:
            conversation = store.create_or_continue(session, env.user_id)
            store.append_turn(session, conversation, message="m", outcome="declined")
            store.append_turn(session, conversation, message="m", outcome="busy")
            store.append_turn(session, conversation, message="m", outcome="declined")
            store.append_turn(session, conversation, message="m", outcome="unavailable")
            store.append_turn(session, conversation, message="m", outcome="declined")
            assert store.lock_on_decline_streak(session, conversation, 3)
            assert store.turn_count(session, conversation.id) == 3

    def test_the_streak_helper(self, env: Env) -> None:
        with env.factory() as session:
            conversation = store.create_or_continue(session, env.user_id)
            for outcome in ("declined", "declined"):
                store.append_turn(session, conversation, message="m", outcome=outcome)
            assert not store.lock_on_decline_streak(session, conversation, 3)
            store.append_turn(session, conversation, message="m", outcome="declined")
            assert store.lock_on_decline_streak(session, conversation, 3)


class TestRateAndQueue:
    def test_the_seventh_turn_in_a_minute_is_429(self, env: Env) -> None:
        env.app.state.settings.rate_limit = True
        install(env.app, FakeChatModel([search_turn()] * 7))
        for _ in range(6):
            assert env.post(message="hi").status_code == 200

        slow = env.post(message="hi")

        assert slow.status_code == 429
        assert 1 <= int(slow.headers["retry-after"]) <= 10

    def test_a_refused_message_does_not_spend_the_bucket(self, env: Env) -> None:
        env.app.state.settings.rate_limit = True
        install(env.app, FakeChatModel([search_turn()] * 6))
        for _ in range(3):
            assert env.post(message="x" * 501).status_code == 400
        for _ in range(6):
            assert env.post(message="hi").status_code == 200

    def test_a_member_with_a_live_turn_is_409(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        ticket = env.app.state.chat_runtime.queue.admit(env.user_id)

        assert env.post(message="hi").status_code == 409
        ticket.release()
        assert env.post(message="hi").status_code == 200

    def test_a_full_line_is_429_busy_with_retry_after(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        queue = env.app.state.chat_runtime.queue
        for other in range(1000, 1006):  # one running, five waiting
            queue.admit(other)

        busy = env.post(message="hi")

        assert busy.status_code == 429
        assert busy.json()["detail"] == "Chat is busy"
        assert int(busy.headers["retry-after"]) > 0
        # Nothing was created or counted for the refused request.
        with env.factory() as session:
            assert session.scalars(select(ChatConversation)).first() is None

    def test_the_place_is_given_back_after_a_turn(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        env.post(message="hi")
        queue = env.app.state.chat_runtime.queue
        assert (queue.running, queue.waiting) == (0, 0)

    def test_more_than_one_worker_cannot_hold_the_cap(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        env.app.state.settings.serve_workers = 2

        assert env.post(message="hi").status_code == 503
        assert env.client.get(CONFIG).json()["available"] is False


class TestConfigAvailability:
    def test_a_member_is_available(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        assert env.client.get(CONFIG).json()["available"] is True

    def test_a_zero_override_is_unavailable(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        with env.factory() as session:
            user = session.get(User, env.user_id)
            assert user is not None
            user.chat_quota_override = 0
            session.commit()
        assert env.client.get(CONFIG).json()["available"] is False

    def test_a_non_member_is_unavailable(self, env: Env) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        with env.factory() as session:
            session.delete(session.get(Member, GOOGLE_EMAIL))
            session.commit()
        assert env.client.get(CONFIG).json()["available"] is False


PRICED = ChatPrice(input=1_000_000, output=1_000_000)


class TestBudget:
    def paid(self, env: Env, cap: int) -> None:
        env.app.state.settings.chat.profiles["local"] = ChatProfile(
            price=PRICED, base_url="http://127.0.0.1:8080/v1"
        )
        env.app.state.settings.chat.monthly_budget_micro_usd = cap

    def spend(self, env: Env, micro: int, day: dt.date) -> None:
        with env.factory() as session:
            session.add(ChatUsageDay(user_id=env.user_id, day=day, cost_micro_usd=micro))
            session.commit()

    def test_pauses_at_the_cap_and_resumes_on_the_first(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        self.paid(env, 1000)
        self.spend(env, 1000, dt.date(2026, 3, 31))
        freeze(monkeypatch, dt.datetime(2026, 3, 31, 10, 0, tzinfo=UTC))

        paused = env.post(message="hi")

        assert paused.status_code == 503
        assert int(paused.headers["retry-after"]) > 0
        assert env.client.get(CONFIG).json()["available"] is False

        freeze(monkeypatch, dt.datetime(2026, 3, 31, 21, 0, tzinfo=UTC))  # 1 April, Israel
        assert env.post(message="hi").status_code == 200
        assert env.client.get(CONFIG).json()["available"] is True

    def test_below_the_cap_it_runs(self, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        self.paid(env, 1000)
        self.spend(env, 999, dt.date(2026, 3, 5))
        freeze(monkeypatch, dt.datetime(2026, 3, 31, 10, 0, tzinfo=UTC))
        assert env.post(message="hi").status_code == 200

    def test_the_free_local_profile_never_pauses(
        self, env: Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        install(env.app, FakeChatModel([search_turn()]))
        env.app.state.settings.chat.monthly_budget_micro_usd = 1
        self.spend(env, 10**6, dt.date(2026, 3, 5))
        freeze(monkeypatch, dt.datetime(2026, 3, 31, 10, 0, tzinfo=UTC))
        assert env.post(message="hi").status_code == 200


class TestBudgetUnit:
    def test_priced_fake_profile(self, env: Env) -> None:
        settings = env.app.state.settings
        settings.chat.monthly_budget_micro_usd = 500
        priced = make_profile("paid", ChatProfile(price=PRICED, model="m"))
        free = make_profile("local", ChatProfile())
        now = dt.datetime(2026, 5, 20, 12, 0, tzinfo=UTC)
        with env.factory() as session:
            assert not budget.paused(session, priced, settings, now)
            session.add(
                ChatUsageDay(user_id=env.user_id, day=dt.date(2026, 5, 2), cost_micro_usd=500)
            )
            session.commit()
            assert budget.paused(session, priced, settings, now)
            assert not budget.paused(session, free, settings, now)
            assert not budget.paused(session, priced, settings, dt.datetime(2026, 6, 1, tzinfo=UTC))
            settings.chat.monthly_budget_micro_usd = 0
            assert not budget.paused(session, priced, settings, now)

    def test_seconds_to_resume_ends_on_the_first_in_israel(self) -> None:
        now = dt.datetime(2026, 3, 31, 20, 0, tzinfo=UTC)  # 23:00 Israel (UTC+3)
        assert budget.seconds_to_resume(now) == 3600
        december = dt.datetime(2026, 12, 31, 21, 0, tzinfo=UTC)  # 23:00 Israel (UTC+2)
        assert budget.seconds_to_resume(december) == 3600

    def test_seconds_to_midnight(self) -> None:
        assert gates.seconds_to_midnight(dt.datetime(2026, 7, 1, 20, 0, tzinfo=UTC)) == 3600
        assert gates.seconds_to_midnight(dt.datetime(2026, 7, 1, 20, 0)) == 3600  # naive is UTC
