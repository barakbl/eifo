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
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from eifo_api.chat import budget, facts, gates
from eifo_api.chat.profiles import profile_for
from eifo_api.chat.queue import AlreadyLive, Busy
from eifo_api.chat.runtime import get_runtime
from eifo_api.chat.sse import KEEPALIVE_FRAME, encode, with_keepalive
from eifo_api.chat.store import (
    ConversationLocked,
    ConversationNotFound,
    create_or_continue,
    jerusalem_day,
    turn_count,
    usage_for_day,
)
from eifo_api.chat.turn import TurnDeps, TurnInput, run_turn
from eifo_api.chat.wording import normalise_lang
from eifo_api.deps import CsrfDep, PrincipalDep
from eifo_api.ratelimit import Draw, Rate
from eifo_api.toggles import is_on
from eifo_core.types import utcnow

logger = logging.getLogger("eifo.api.chat")

#: The toggle that gates every chat route. Created Off on deploy.
CHAT_TOGGLE = "eifo-193-chat"
#: A ceiling on what is parsed at all; the member's limit is ``chat.max_message_chars``,
#: answered with 400 in the handler rather than 422 here.
MAX_BODY_MESSAGE_CHARS = 20_000


def require_chat_on(request: Request) -> None:
    """404 unless the chat toggle is on for this caller."""
    if not is_on(request, CHAT_TOGGLE):
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(tags=["chat"], dependencies=[Depends(require_chat_on)])


class TurnRequest(BaseModel):
    """One message from the member."""

    message: str = Field(max_length=MAX_BODY_MESSAGE_CHARS)
    #: Continue this conversation; omitted starts a new one.
    conversation_id: int | None = None
    #: The interface language, ``he`` or ``en``; omitted reads ``Accept-Language``.
    lang: str | None = Field(default=None, max_length=16)


class ChatConfigOut(BaseModel):
    """What the chat panel needs before the first message."""

    #: False while the model runtime is down, chat is paused or cannot run here.
    available: bool
    #: The model's name for the interface.
    label: str
    #: Turns left today.
    turns_left: int | None = None
    turns_today: int = 0
    #: Suggested first messages.
    starters: list[str] = Field(default_factory=list)
    profile: str


def _single_worker(request: Request) -> bool:
    """The queue lives in one process, so chat runs only with one API worker."""
    return bool(request.app.state.settings.serve_workers <= 1)


@router.get("/me/chat/config", response_model=ChatConfigOut, summary="Chat settings for you")
async def chat_config(request: Request, principal: PrincipalDep) -> ChatConfigOut:
    """Whether chat can answer now, which model, and today's use."""
    app = request.app
    settings = app.state.settings
    now = utcnow()
    profile = profile_for(principal.user, settings)
    runtime = get_runtime(app)
    available = _single_worker(request) and await runtime.available(profile)
    with app.state.session_factory() as session:
        usage = usage_for_day(session, principal.user.id, now=now)
        used = usage.turns if usage is not None else 0
        left = gates.turns_left(session, settings, principal, now)
        if budget.paused(session, profile, settings, now):
            available = False
        if not gates.can_chat(session, settings, principal):
            available = False
    return ChatConfigOut(
        available=available,
        label=profile.label,
        turns_left=left,
        turns_today=used,
        starters=[],
        profile=profile.key,
    )


@router.post(
    "/me/chat/turns",
    summary="Send a message; the answer streams back as server-sent events",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {}}},
        400: {"description": "Empty or too long a message"},
        401: {"description": "Not signed in"},
        403: {"description": "Not a member, an API token, no CSRF token, or chat is off for you"},
        404: {"description": "No such conversation"},
        409: {"description": "A turn is already running, or the conversation is closed or full"},
        429: {"description": "Too fast, today's turns used, or Chat is busy"},
        503: {"description": "Chat is paused or cannot run in this deployment"},
    },
)
async def post_turn(
    body: TurnRequest, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> StreamingResponse:
    """Events: ``turn``, ``queue``, ``status``, ``results``, ``text``, ``done`` and ``error``."""
    app = request.app
    settings = app.state.settings
    limits = settings.chat
    user_id = principal.user.id
    now = utcnow()
    source_ids = list(principal.user.my_source_ids or [])
    lang = normalise_lang(body.lang or request.headers.get("accept-language"))
    profile = profile_for(principal.user, settings)
    runtime = get_runtime(app)
    queue = runtime.queue
    message = body.message.strip()

    with app.state.session_factory() as session:
        gates.member_gate(session, settings, principal)
        if not message:
            raise HTTPException(status_code=400, detail="Write a message first.")
        if len(message) > limits.max_message_chars:
            raise HTTPException(
                status_code=400,
                detail=f"Messages are limited to {limits.max_message_chars} characters.",
            )
        if not _single_worker(request):
            raise HTTPException(status_code=503, detail="Chat needs a single API worker.")
        conversation_id = body.conversation_id
        if conversation_id is not None:
            try:
                create_or_continue(session, user_id, conversation_id)
            except ConversationNotFound:
                raise HTTPException(status_code=404, detail="No such conversation") from None
            except ConversationLocked:
                raise HTTPException(status_code=409, detail="This conversation is closed") from None
            if turn_count(session, conversation_id) >= limits.max_conversation_turns:
                raise HTTPException(status_code=409, detail="This conversation is full")
        if budget.paused(session, profile, settings, now):
            raise HTTPException(
                status_code=503,
                detail="Chat is paused until next month.",
                headers={"Retry-After": str(budget.seconds_to_resume(now))},
            )
        if queue.is_live(user_id):
            raise HTTPException(status_code=409, detail="You already have a turn running")
        if settings.rate_limit:
            wait = app.state.rate_buckets.take(
                [
                    Draw(
                        f"chat-turn:{user_id}",
                        Rate(
                            per_second=limits.turns_per_minute / 60, burst=limits.turns_per_minute
                        ),
                    )
                ]
            )
            if wait > 0:
                raise HTTPException(
                    status_code=429,
                    detail="Slow down a little.",
                    headers={"Retry-After": str(max(1, int(wait + 0.999)))},
                )
        gates.check_quota(session, settings, principal, now)
        try:
            ticket = queue.admit(user_id)
        except AlreadyLive:
            raise HTTPException(status_code=409, detail="You already have a turn running") from None
        except Busy as busy:
            raise HTTPException(
                status_code=429,
                detail="Chat is busy",
                headers={"Retry-After": str(busy.retry_after)},
            ) from None
        try:
            conversation = create_or_continue(session, user_id, conversation_id)
            conversation_id = conversation.id
            services = facts.saved_service_names(session, source_ids)
        except BaseException:
            ticket.release()
            raise

    inp = TurnInput(
        user_id=user_id,
        conversation_id=conversation_id,
        message=message,
        lang=lang,
        today=jerusalem_day(now),
        services=tuple(services),
    )
    try:
        deps = TurnDeps(
            model=runtime.model_for(profile),
            tools=runtime.tools,
            profile=profile,
            token=runtime.minter.token_for(user_id),
            session_factory=app.state.session_factory,
            toggle_on=lambda: is_on(request, CHAT_TOGGLE),
            ticket=ticket,
            queue_wait_seconds=limits.queue_wait_seconds,
            decline_lock=limits.decline_lock,
        )
    except BaseException:
        ticket.release()
        raise
    return StreamingResponse(
        _frames(request, deps, inp),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        # In case the stream never starts (the client left first): nothing else
        # would give the place back.
        background=BackgroundTask(ticket.release),
    )


async def _frames(request: Request, deps: TurnDeps, inp: TurnInput) -> AsyncIterator[str]:
    """The turn's events as SSE frames, with a comment when it goes quiet."""
    try:
        async with aclosing(with_keepalive(run_turn(deps, inp))) as events:
            async for event in events:
                if event is None:
                    if await request.is_disconnected():
                        return  # closes the stream, and with it the model's
                    yield KEEPALIVE_FRAME
                else:
                    yield encode(event)
    finally:
        if deps.ticket is not None:
            deps.ticket.release()
