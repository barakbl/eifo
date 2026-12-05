"""The turn queue, alone and under the turn loop: positions, busy, cancel, the wait cap."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from turn_fakes import StubTools, make_deps, make_input, new_member

from eifo_api.chat import store
from eifo_api.chat.messages import TextDelta
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.queue import AlreadyLive, Busy, QueueTimeout, Ticket, TurnQueue
from eifo_api.chat.turn import Done, Failed, Queued, TurnStarted, run_turn
from eifo_core.models import ChatTurn

Factory = sessionmaker[Session]


def full_queue() -> tuple[TurnQueue, list[Ticket]]:
    """One running and five waiting, for members 0 to 5."""
    queue = TurnQueue(concurrency=1, size=5)
    return queue, [queue.admit(user) for user in range(6)]


class TestAdmit:
    def test_one_runs_and_five_wait_in_order(self) -> None:
        queue, tickets = full_queue()

        assert tickets[0].running
        assert [t.position for t in tickets] == [0, 1, 2, 3, 4, 5]
        assert (queue.running, queue.waiting) == (1, 5)

    def test_the_next_request_is_busy_with_a_retry_after(self) -> None:
        queue, _ = full_queue()

        with pytest.raises(Busy) as busy:
            queue.admit(99)

        assert busy.value.retry_after > 0

    def test_a_member_with_a_live_turn_is_refused(self) -> None:
        queue, _ = full_queue()
        assert queue.is_live(3)
        with pytest.raises(AlreadyLive):
            queue.admit(3)
        with pytest.raises(AlreadyLive):
            queue.admit(0)

    def test_a_zero_size_line_refuses_whoever_cannot_run(self) -> None:
        queue = TurnQueue(concurrency=1, size=0)
        queue.admit(1)
        with pytest.raises(Busy):
            queue.admit(2)

    def test_more_than_one_slot(self) -> None:
        queue = TurnQueue(concurrency=2, size=1)
        tickets = [queue.admit(user) for user in range(3)]
        assert [t.running for t in tickets] == [True, True, False]


class TestRelease:
    def test_finishing_promotes_the_first_waiter_and_moves_the_rest_up(self) -> None:
        queue, tickets = full_queue()

        tickets[0].release()

        assert tickets[1].running
        assert [t.position for t in tickets[2:]] == [1, 2, 3, 4]
        assert not queue.is_live(0)

    def test_cancelling_while_queued_frees_the_place(self) -> None:
        queue, tickets = full_queue()

        tickets[3].release()

        assert [t.position for t in (tickets[1], tickets[2], tickets[4], tickets[5])] == [
            1,
            2,
            3,
            4,
        ]
        assert not queue.is_live(3)
        queue.admit(99)  # the freed place is usable again
        with pytest.raises(Busy):
            queue.admit(100)

    def test_release_twice_does_nothing_more(self) -> None:
        _, tickets = full_queue()
        tickets[0].release()
        tickets[0].release()
        assert tickets[1].running
        assert not tickets[2].running

    def test_a_leaked_slot_is_reclaimed_after_the_hold_limit(self) -> None:
        now = [0.0]
        queue = TurnQueue(1, 1, clock=lambda: now[0], max_hold=100)
        queue.admit(1)
        waiting = queue.admit(2)

        now[0] = 50
        assert not waiting.running
        now[0] = 101
        assert not queue.is_live(1)
        assert waiting.running


class TestWait:
    def test_reports_each_position_then_returns_when_promoted(self) -> None:
        async def go() -> list[int]:
            _, tickets = full_queue()
            seen: list[int] = []

            async def waiter() -> None:
                async for position in tickets[3].wait(5):
                    seen.append(position)

            task = asyncio.create_task(waiter())
            await asyncio.sleep(0)
            for ticket in tickets[:3]:
                ticket.release()
                await asyncio.sleep(0.01)
            await asyncio.wait_for(task, 1)
            return seen

        assert asyncio.run(go()) == [3, 2, 1]

    def test_a_running_ticket_has_nothing_to_wait_for(self) -> None:
        async def go() -> list[int]:
            ticket = TurnQueue().admit(1)
            return [position async for position in ticket.wait(1)]

        assert asyncio.run(go()) == []

    def test_gives_up_after_the_cap(self) -> None:
        async def go() -> None:
            _, tickets = full_queue()
            async for _ in tickets[1].wait(0.05):
                pass

        with pytest.raises(QueueTimeout):
            asyncio.run(go())


def stored(factory: Factory) -> list[ChatTurn]:
    with factory() as session:
        return list(session.scalars(select(ChatTurn).order_by(ChatTurn.id)))


def answering() -> FakeChatModel:
    return FakeChatModel([Turn((TextDelta("Which service?"),))])


class TestTurnsInTheQueue:
    def test_a_waiting_turn_gets_queue_events_then_runs(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)

        async def go() -> list[Any]:
            queue = TurnQueue(1, 5)
            holder = queue.admit(900)
            ticket = queue.admit(user)
            deps = make_deps(session_factory, answering(), StubTools())
            deps.ticket = ticket
            events: list[Any] = []

            async def consume() -> None:
                async for event in run_turn(deps, make_input(user, conversation)):
                    events.append(event)

            task = asyncio.create_task(consume())
            await asyncio.sleep(0.05)
            assert [type(e) for e in events] == [TurnStarted, Queued]
            holder.release()
            await asyncio.wait_for(task, 2)
            assert not queue.is_live(user)
            return events

        events = asyncio.run(go())

        assert events[1] == Queued(1)
        assert events[1].data() == {"position": 1}
        assert Queued.name == "queue"
        assert isinstance(events[-1], Done)
        assert events[-1].outcome == "clarified"

    def test_past_the_cap_the_turn_ends_busy_and_costs_nothing(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)

        async def go() -> list[Any]:
            queue = TurnQueue(1, 5)
            queue.admit(900)
            deps = make_deps(session_factory, answering(), StubTools())
            deps.ticket = queue.admit(user)
            deps.queue_wait_seconds = 0.05
            events = [e async for e in run_turn(deps, make_input(user, conversation))]
            assert not queue.is_live(user)  # the place went back
            return events

        events = asyncio.run(go())

        assert [type(e) for e in events] == [TurnStarted, Queued, Failed, Done]
        assert events[2].code == "busy"
        assert events[3].outcome == "busy"
        with session_factory() as session:
            usage = store.usage_for_day(session, user)
            assert usage is not None
            assert (usage.turns, usage.declines) == (0, 0)
        assert [t.outcome for t in stored(session_factory)] == ["busy"]

    def test_cancelling_while_queued_frees_the_place_and_costs_nothing(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)

        async def go() -> TurnQueue:
            queue = TurnQueue(1, 5)
            queue.admit(900)
            deps = make_deps(session_factory, answering(), StubTools())
            deps.ticket = queue.admit(user)
            events = run_turn(deps, make_input(user, conversation))
            assert isinstance(await anext(events), TurnStarted)
            assert await anext(events) == Queued(1)
            await events.aclose()  # the member went away
            return queue

        queue = asyncio.run(go())

        assert queue.waiting == 0
        assert not queue.is_live(user)
        assert [t.outcome for t in stored(session_factory)] == ["cancelled"]
        with session_factory() as session:
            usage = store.usage_for_day(session, user)
            assert usage is not None
            assert usage.turns == 0

    def test_the_slot_is_released_as_soon_as_the_model_is_done(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)

        async def go() -> bool:
            queue = TurnQueue(1, 5)
            deps = make_deps(session_factory, answering(), StubTools())
            deps.ticket = queue.admit(user)
            async for _ in run_turn(deps, make_input(user, conversation)):
                pass
            return queue.is_live(user)

        assert asyncio.run(go()) is False
