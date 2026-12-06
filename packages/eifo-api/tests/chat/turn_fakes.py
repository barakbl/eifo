"""Stand-ins for the turn loop's collaborators: tools, a slow model, a conversation."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from eifo_api.chat.bridge import ToolResult
from eifo_api.chat.messages import Part
from eifo_api.chat.models.base import Finish, ModelRequest, ModelStream, ToolSpec
from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.chat.profiles import Profile
from eifo_api.chat.turn import Event, TurnDeps, TurnInput, run_turn
from eifo_core.enums import AuthProvider
from eifo_core.models import ChatConversation, User
from eifo_core.settings import ChatCapabilities, ChatPrice
from eifo_core.types import utcnow

PREFIX = "FIXED PREFIX"


def card(title_id: int, name: str = "Title", year: int = 2020, **more: Any) -> dict[str, Any]:
    return {"id": title_id, "name_en": name, "name_he": None, "year": year, **more}


def listing(*cards: dict[str, Any], total: int | None = None) -> ToolResult:
    """A listing tool's answer: the raw cards, and the shaped text with a total."""
    body = {"total": len(cards) if total is None else total, "results": []}
    return ToolResult(json.dumps(body), list(cards))


def lookup(*titles: tuple[int, str]) -> ToolResult:
    """What ``find`` answers."""
    body = {"titles": [{"id": i, "name": n} for i, n in titles], "people": []}
    return ToolResult(json.dumps(body), [])


class StubTools:
    """A ``Toolbox`` that answers from a table and remembers what it was asked."""

    def __init__(
        self,
        answers: dict[str, ToolResult] | None = None,
        *,
        delay: float = 0.0,
        meet: int = 0,
        on_call: Callable[[str], None] | None = None,
    ) -> None:
        self.answers = answers or {}
        self.delay = delay
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.pages: list[int] = []
        self._meet = meet
        self._arrived = 0
        self._together = asyncio.Event()
        self._on_call = on_call

    async def prefix(self) -> str:
        return PREFIX

    async def specs(self) -> tuple[ToolSpec, ...]:
        return (ToolSpec("search_titles", "d", {"type": "object"}),)

    async def call(
        self, token: str, name: str, arguments: dict[str, Any], page: int = 1
    ) -> ToolResult:
        self.calls.append((token, name, arguments))
        self.pages.append(page)
        if self._on_call is not None:
            self._on_call(name)
        if self._meet:
            # Every caller waits for the others: only parallel calls get past.
            self._arrived += 1
            if self._arrived >= self._meet:
                self._together.set()
            await asyncio.wait_for(self._together.wait(), timeout=2)
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.answers.get(name, ToolResult("{}", []))


class HangingModel(FakeChatModel):
    """Answers like its script, except that the call after the first never finishes."""

    def __init__(self, script: list[Any], *, hang_from: int = 1, **kwargs: Any) -> None:
        super().__init__(script, **kwargs)
        self.hang_from = hang_from
        self.opened = asyncio.Event()
        self.closed = False

    async def stream(self, request: ModelRequest) -> ModelStream:
        if len(self.requests) < self.hang_from:
            return await super().stream(request)
        self.requests.append(request)
        return ModelStream(self._hang())

    async def _hang(self) -> AsyncIterator[Part | Finish]:
        self.opened.set()
        try:
            await asyncio.sleep(30)
            raise AssertionError("the turn should have been cut off")
        finally:
            self.closed = True
        yield  # type: ignore[unreachable]  # makes this an async generator


class ProbedModel(FakeChatModel):
    """A fake with a ``healthy()`` probe that answers from a list (the last one repeats)."""

    def __init__(self, answers: list[bool]) -> None:
        super().__init__([])
        self._answers = answers
        self.asked = 0

    async def healthy(self) -> bool:
        answer = self._answers[min(self.asked, len(self._answers) - 1)]
        self.asked += 1
        return answer


def make_profile(
    *,
    advice: bool = False,
    max_steps: int = 2,
    price: ChatPrice | None = None,
    max_tool_result_chars: int = 0,
) -> Profile:
    return Profile(
        key="local" if not advice else "strong",
        adapter="openai",
        model="m",
        base_url="",
        label="Local" if not advice else "Strong",
        price=price or ChatPrice(),
        capabilities=ChatCapabilities(
            advice=advice, max_steps=max_steps, max_tool_result_chars=max_tool_result_chars
        ),
    )


def new_member(session_factory: sessionmaker[Session], subject: str = "member") -> tuple[int, int]:
    """A member and an empty conversation of theirs: ``(user_id, conversation_id)``."""
    with session_factory() as session:
        user = User(auth_provider=AuthProvider.GOOGLE, auth_subject=subject, display_name=subject)
        session.add(user)
        session.commit()
        now = utcnow()
        conversation = ChatConversation(user_id=user.id, created_at=now, last_turn_at=now)
        session.add(conversation)
        session.commit()
        return user.id, conversation.id


def make_deps(
    session_factory: sessionmaker[Session],
    model: FakeChatModel,
    tools: StubTools,
    *,
    profile: Profile | None = None,
    toggle_on: Callable[[], bool] = lambda: True,
    deadline_seconds: float = 45.0,
) -> TurnDeps:
    return TurnDeps(
        model=model,
        tools=tools,
        profile=profile or make_profile(),
        token="member-token",
        session_factory=session_factory,
        toggle_on=toggle_on,
        deadline_seconds=deadline_seconds,
    )


def make_input(
    user_id: int, conversation_id: int, message: str = "comedies", lang: str = "en"
) -> TurnInput:
    import datetime as dt

    return TurnInput(
        user_id=user_id,
        conversation_id=conversation_id,
        message=message,
        lang="he" if lang == "he" else "en",
        today=dt.date(2026, 12, 5),
        services=("Netflix",),
    )


async def collect(deps: TurnDeps, inp: TurnInput) -> list[Event]:
    return [event async for event in run_turn(deps, inp)]
