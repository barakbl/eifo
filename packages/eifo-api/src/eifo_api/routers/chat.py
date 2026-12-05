"""The chat assistant: ``POST /me/chat/turns`` (server-sent events) and ``GET /me/chat/config``.

Everything here is behind the ``eifo-193-chat`` toggle: with it off the routes
answer 404 as if they did not exist, to anonymous callers too. A turn that is
already running checks the toggle again before each step and stops if it went
off (see :mod:`eifo_api.chat.turn`).

Privacy: no message or reply is logged here, only ids and counts.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from eifo_api.chat import facts
from eifo_api.chat.profiles import profile_for
from eifo_api.chat.runtime import get_runtime
from eifo_api.chat.sse import KEEPALIVE_FRAME, encode, with_keepalive
from eifo_api.chat.store import (
    ConversationLocked,
    ConversationNotFound,
    create_or_continue,
    jerusalem_day,
    usage_for_day,
)
from eifo_api.chat.turn import TurnDeps, TurnInput, run_turn
from eifo_api.chat.wording import normalise_lang
from eifo_api.deps import CsrfDep, PrincipalDep
from eifo_api.toggles import is_on

logger = logging.getLogger("eifo.api.chat")

#: The toggle that gates every chat route. Created Off on deploy.
CHAT_TOGGLE = "eifo-193-chat"
MAX_MESSAGE_CHARS = 2000


def require_chat_on(request: Request) -> None:
    """404 unless the chat toggle is on for this caller."""
    if not is_on(request, CHAT_TOGGLE):
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(tags=["chat"], dependencies=[Depends(require_chat_on)])


class TurnRequest(BaseModel):
    """One message from the member."""

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    #: Continue this conversation; omitted starts a new one.
    conversation_id: int | None = None
    #: The interface language, ``he`` or ``en``; omitted reads ``Accept-Language``.
    lang: str | None = Field(default=None, max_length=16)

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message is empty")
        return value.strip()


class ChatConfigOut(BaseModel):
    """What the chat panel needs before the first message."""

    #: False while the model runtime is down.
    available: bool
    #: The model's name for the interface.
    label: str
    #: Turns left today; null while no daily limit applies.
    turns_left: int | None = None
    turns_today: int = 0
    #: Suggested first messages.
    starters: list[str] = Field(default_factory=list)
    profile: str


@router.get("/me/chat/config", response_model=ChatConfigOut, summary="Chat settings for you")
async def chat_config(request: Request, principal: PrincipalDep) -> ChatConfigOut:
    """Whether chat can answer now, which model, and today's use."""
    app = request.app
    profile = profile_for(principal.user, app.state.settings)
    runtime = get_runtime(app)
    available = await runtime.available(profile)
    with app.state.session_factory() as session:
        usage = usage_for_day(session, principal.user.id)
        used = usage.turns if usage is not None else 0
    return ChatConfigOut(
        available=available,
        label=profile.label,
        turns_left=None,
        turns_today=used,
        starters=[],
        profile=profile.key,
    )


@router.post(
    "/me/chat/turns",
    summary="Send a message; the answer streams back as server-sent events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def post_turn(
    body: TurnRequest, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> StreamingResponse:
    """Events: ``turn``, ``status``, ``results``, ``text``, ``done`` and ``error``."""
    app = request.app
    user_id = principal.user.id
    source_ids = list(principal.user.my_source_ids or [])
    lang = normalise_lang(body.lang or request.headers.get("accept-language"))
    profile = profile_for(principal.user, app.state.settings)
    runtime = get_runtime(app)

    with app.state.session_factory() as session:
        try:
            conversation = create_or_continue(session, user_id, body.conversation_id)
        except ConversationNotFound:
            raise HTTPException(status_code=404, detail="No such conversation") from None
        except ConversationLocked:
            raise HTTPException(status_code=409, detail="This conversation is closed") from None
        conversation_id = conversation.id
        services = facts.saved_service_names(session, source_ids)

    inp = TurnInput(
        user_id=user_id,
        conversation_id=conversation_id,
        message=body.message,
        lang=lang,
        today=jerusalem_day(),
        services=tuple(services),
    )
    deps = TurnDeps(
        model=runtime.model_for(profile),
        tools=runtime.tools,
        profile=profile,
        token=runtime.minter.token_for(user_id),
        session_factory=app.state.session_factory,
        toggle_on=lambda: is_on(request, CHAT_TOGGLE),
        slot=lambda: runtime.slot(user_id),
    )
    return StreamingResponse(
        _frames(request, deps, inp),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def _frames(request: Request, deps: TurnDeps, inp: TurnInput) -> AsyncIterator[str]:
    """The turn's events as SSE frames, with a comment when it goes quiet."""
    async with aclosing(with_keepalive(run_turn(deps, inp))) as events:
        async for event in events:
            if event is None:
                if await request.is_disconnected():
                    return  # closes the stream, and with it the model's
                yield KEEPALIVE_FRAME
            else:
                yield encode(event)
