"""The turn queue: one model turn at a time, a few waiting behind it.

The local model has one slot, so turns take it in turn. A request is admitted
(``admit``) before the stream starts, which is where "this member already has a
turn" and "Chat is busy" are decided; the ticket it gets is then waited on
(``Ticket.wait``) from inside the stream, which reports the member's place in
line, and released when the turn ends, however it ends.

In process and single threaded (the event loop): it holds only while the API
runs one worker, which the chat router checks (``serve_workers``).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable

#: What a refused member is told to wait before trying again.
RETRY_AFTER_SECONDS = 15
#: A running ticket this old is taken to have leaked (its stream never started
#: or never closed) and is reclaimed, so one lost ticket cannot block chat for good.
MAX_HOLD_SECONDS = 600.0


class AlreadyLive(Exception):  # noqa: N818 - reads as the domain condition
    """The member already has a turn running or waiting."""


class Busy(Exception):  # noqa: N818
    """The line is full."""

    def __init__(self, retry_after: int = RETRY_AFTER_SECONDS) -> None:
        super().__init__("chat is busy")
        self.retry_after = retry_after


class QueueTimeout(Exception):  # noqa: N818
    """A turn waited for the slot for as long as it may."""


class Ticket:
    """A member's place in the line, then their hold on the slot."""

    def __init__(self, queue: TurnQueue, user_id: int) -> None:
        self._queue = queue
        self.user_id = user_id
        self.running = False
        self.released = False
        self.since = 0.0
        self._changed = asyncio.Event()

    @property
    def position(self) -> int:
        """1-based place among those waiting; 0 once running or released."""
        return self._queue.position(self)

    async def wait(self, timeout: float) -> AsyncIterator[int]:
        """Yield the position each time it changes; return when the slot is ours.

        Raises:
            QueueTimeout: still waiting after ``timeout`` seconds.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        last = -1
        while not self.running:
            position = self.position
            self._changed.clear()
            if position != last:
                last = position
                yield position
                continue  # re-check: the state may have moved while the consumer ran
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise QueueTimeout
            try:
                await asyncio.wait_for(self._changed.wait(), remaining)
            except TimeoutError:
                if self.running:
                    return
                raise QueueTimeout from None

    def release(self) -> None:
        """Give up the place or the slot. Safe to call more than once."""
        self._queue.release(self)


class TurnQueue:
    """``concurrency`` turns run, up to ``size`` more wait, the rest are refused."""

    def __init__(
        self,
        concurrency: int = 1,
        size: int = 5,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_hold: float = MAX_HOLD_SECONDS,
    ) -> None:
        self.concurrency = concurrency
        self.size = size
        self._clock = clock
        self._max_hold = max_hold
        self._running: list[Ticket] = []
        self._waiting: list[Ticket] = []

    def is_live(self, user_id: int) -> bool:
        """Whether the member has a turn running or waiting."""
        self._reclaim()
        return any(t.user_id == user_id for t in (*self._running, *self._waiting))

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    @property
    def running(self) -> int:
        return len(self._running)

    def admit(self, user_id: int) -> Ticket:
        """Take a place, or say why not.

        Raises:
            AlreadyLive: the member already has a turn.
            Busy: the slot is taken and the line is full.
        """
        if self.is_live(user_id):
            raise AlreadyLive(user_id)
        ticket = Ticket(self, user_id)
        if len(self._running) < self.concurrency and not self._waiting:
            self._start(ticket)
            return ticket
        if len(self._waiting) >= self.size:
            raise Busy
        self._waiting.append(ticket)
        return ticket

    def position(self, ticket: Ticket) -> int:
        try:
            return self._waiting.index(ticket) + 1
        except ValueError:
            return 0

    def release(self, ticket: Ticket) -> None:
        if ticket.released:
            return
        ticket.released = True
        was_waiting = ticket in self._waiting
        if was_waiting:
            self._waiting.remove(ticket)
        if ticket in self._running:
            self._running.remove(ticket)
        ticket.running = False
        ticket._changed.set()
        self._promote()
        if was_waiting:
            self._notify()

    def _start(self, ticket: Ticket) -> None:
        ticket.running = True
        ticket.since = self._clock()
        self._running.append(ticket)
        ticket._changed.set()

    def _promote(self) -> None:
        while self._waiting and len(self._running) < self.concurrency:
            self._start(self._waiting.pop(0))
        self._notify()

    def _notify(self) -> None:
        for ticket in self._waiting:
            ticket._changed.set()

    def _reclaim(self) -> None:
        now = self._clock()
        for ticket in [t for t in self._running if now - t.since > self._max_hold]:
            self.release(ticket)
