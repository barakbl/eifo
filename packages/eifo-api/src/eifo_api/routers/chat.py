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
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from eifo_api.chat import budget, facts, gates
from eifo_api.chat.debug import DebugTrace
from eifo_api.chat.instant import (
    MAX_TITLE_CHARS,
    RECIPES,
    clean_refine_args,
    recipe_call,
    run_instant,
    title_call,
)
from eifo_api.chat.messages import ToolCallDone
from eifo_api.chat.profiles import profile_for
from eifo_api.chat.prompt import MAX_CHAT_RESULTS
from eifo_api.chat.queue import AlreadyLive, Busy
from eifo_api.chat.runtime import get_runtime
from eifo_api.chat.sse import KEEPALIVE_FRAME, encode, with_keepalive
from eifo_api.chat.store import (
    ConversationLocked,
    ConversationNotFound,
    create_or_continue,
    delete_all,
    delete_conversation,
    jerusalem_day,
    list_conversations,
    mark_notice_seen,
    notice_seen,
    owned_conversation,
    replay,
    set_feedback,
    turn_count,
    usage_for_day,
)
from eifo_api.chat.turn import Event, TurnDeps, TurnInput, _json, run_turn
from eifo_api.chat.wording import PAGED_TOOLS, normalise_lang, notice_text
from eifo_api.converters import hydrate_titles, to_card
from eifo_api.deps import CsrfDep, PrincipalDep
from eifo_api.metrics import chat as chat_metrics
from eifo_api.ratelimit import Draw, Rate
from eifo_api.routers.catalog import _suggest_titles
from eifo_api.toggles import is_on
from eifo_core.types import utcnow

logger = logging.getLogger("eifo.api.chat")

#: The toggle that gates every chat route. Created Off on deploy.
CHAT_TOGGLE = "eifo-193-chat"
#: Shows an administrator each turn's model steps, tool calls and why it ended.
#: Created Off on deploy; a member who is not an administrator never gets it.
CHAT_DEBUG_TOGGLE = "eifo-193-chat-debug"
#: A ceiling on what is parsed at all; the member's limit is ``chat.max_message_chars``,
#: answered with 400 in the handler rather than 422 here.
MAX_BODY_MESSAGE_CHARS = 20_000


def require_chat_on(request: Request) -> None:
    """404 unless the chat toggle is on for this caller."""
    if not is_on(request, CHAT_TOGGLE):
        raise HTTPException(status_code=404, detail="Not Found")


def debug_on(request: Request, principal: PrincipalDep) -> bool:
    """Whether this caller gets the debug trace: an administrator with the toggle on.

    The admin check comes first, so a member who is not an administrator never
    touches the debug toggle.
    """
    return bool(principal.is_admin and is_on(request, CHAT_DEBUG_TOGGLE))


router = APIRouter(tags=["chat"], dependencies=[Depends(require_chat_on)])


class TurnRequest(BaseModel):
    """One message from the member."""

    message: str = Field(max_length=MAX_BODY_MESSAGE_CHARS)
    #: Continue this conversation; omitted starts a new one.
    conversation_id: int | None = None
    #: The interface language, ``he`` or ``en``; omitted reads ``Accept-Language``.
    lang: str | None = Field(default=None, max_length=16)


class NoticeOut(BaseModel):
    """The first-use notice for the member's current profile."""

    text: str
    #: Changes with the profile's provider or model.
    key: str
    #: Whether the member already acknowledged this notice.
    seen: bool


class RecipeRequest(BaseModel):
    """Run a starter chip."""

    conversation_id: int | None = None
    lang: str | None = Field(default=None, max_length=16)


class RefineRequest(BaseModel):
    """Re-run a result's call with the arguments of one of its refine chips."""

    conversation_id: int
    tool: str = Field(max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    #: What the chip said; stored as the member's message.
    label: str = Field(default="", max_length=200)
    lang: str | None = Field(default=None, max_length=16)


class MoreRequest(BaseModel):
    """The next page of a result's listing."""

    conversation_id: int
    tool: str = Field(max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    page: int = Field(ge=2, le=50)


class StarterOut(BaseModel):
    key: str
    label: str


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
    starters: list[StarterOut] = Field(default_factory=list)
    profile: str
    notice: NoticeOut
    #: Whether the debug panel is shown to this caller (an administrator, toggle on).
    debug: bool = False


def _single_worker(request: Request) -> bool:
    """The queue lives in one process, so chat runs only with one API worker."""
    return bool(request.app.state.settings.serve_workers <= 1)


@router.get("/me/chat/config", response_model=ChatConfigOut, summary="Chat settings for you")
async def chat_config(
    request: Request, principal: PrincipalDep, lang: str | None = None
) -> ChatConfigOut:
    """Whether chat can answer now, which model, and today's use."""
    app = request.app
    settings = app.state.settings
    now = utcnow()
    chat_lang = normalise_lang(lang or request.headers.get("accept-language"))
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
        seen = notice_seen(session, principal.user.id, profile.notice_key)
    notice = NoticeOut(
        text=notice_text(profile, normalise_lang(lang or request.headers.get("accept-language"))),
        key=profile.notice_key,
        seen=seen,
    )
    return ChatConfigOut(
        available=available,
        label=profile.label,
        turns_left=left,
        turns_today=used,
        starters=[StarterOut(key=r.key, label=r.label(chat_lang)) for r in RECIPES.values()],
        profile=profile.key,
        notice=notice,
        debug=debug_on(request, principal),
    )


class ConversationOut(BaseModel):
    id: int
    title: str | None
    created_at: str
    last_turn_at: str
    locked: bool


class TurnOut(BaseModel):
    id: int
    message: str
    reply: str | None
    created_at: str
    #: Cards re-fetched from the stored title ids, in order; gone titles are dropped.
    cards: list[dict[str, Any]]
    #: The turn's debug trace; only ever sent to an administrator with the toggle on.
    debug: dict[str, Any] | None = None


class ConversationDetailOut(BaseModel):
    id: int
    title: str | None
    locked: bool
    turns: list[TurnOut]
    #: Whether the debug panel is on for this caller, so a turn without a trace can say so.
    debug_enabled: bool = False


class DeletedOut(BaseModel):
    deleted: int


@router.get(
    "/me/chat/conversations",
    response_model=list[ConversationOut],
    summary="Your past conversations, newest first",
)
async def list_my_conversations(
    request: Request, response: Response, principal: PrincipalDep
) -> list[ConversationOut]:
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.session_factory() as session:
        return [
            ConversationOut(
                id=row.id,
                title=row.title,
                created_at=row.created_at.isoformat(),
                last_turn_at=row.last_turn_at.isoformat(),
                locked=bool(row.locked),
            )
            for row in list_conversations(session, principal.user.id)
        ]


@router.get(
    "/me/chat/conversations/{conversation_id}",
    response_model=ConversationDetailOut,
    summary="Replay one of your conversations",
)
async def get_my_conversation(
    conversation_id: int, request: Request, response: Response, principal: PrincipalDep
) -> ConversationDetailOut:
    response.headers["Cache-Control"] = "no-store"
    user_id = principal.user.id
    show_debug = debug_on(request, principal)
    with request.app.state.session_factory() as session:
        try:
            turns = replay(session, user_id, conversation_id)
        except ConversationNotFound:
            raise HTTPException(status_code=404, detail="No such conversation") from None
        conversation = owned_conversation(session, user_id, conversation_id)
        wanted: list[int] = []
        for turn in turns:
            wanted.extend(i for i in (turn.result_ids or []) if isinstance(i, int))
        found = {
            title.id: to_card(title).model_dump(mode="json")
            for title in hydrate_titles(session, list(dict.fromkeys(wanted)))
        }
        return ConversationDetailOut(
            id=conversation_id,
            title=conversation.title if conversation else None,
            locked=bool(conversation.locked) if conversation else False,
            turns=[
                TurnOut(
                    id=turn.id,
                    message=turn.message,
                    reply=turn.reply,
                    created_at=turn.created_at.isoformat(),
                    cards=[
                        found[i]
                        for i in dict.fromkeys(turn.result_ids or [])
                        if isinstance(i, int) and i in found
                    ],
                    debug=turn.debug if show_debug else None,
                )
                for turn in turns
            ],
            debug_enabled=show_debug,
        )


@router.delete(
    "/me/chat/conversations/{conversation_id}",
    status_code=204,
    summary="Delete one of your conversations, now",
)
async def delete_my_conversation(
    conversation_id: int, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> Response:
    with request.app.state.session_factory() as session:
        if not delete_conversation(session, principal.user.id, conversation_id):
            raise HTTPException(status_code=404, detail="No such conversation")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete(
    "/me/chat/conversations",
    response_model=DeletedOut,
    summary="Delete all your conversations, now",
)
async def delete_my_conversations(
    request: Request, response: Response, principal: PrincipalDep, _csrf: CsrfDep
) -> DeletedOut:
    response.headers["Cache-Control"] = "no-store"
    with request.app.state.session_factory() as session:
        return DeletedOut(deleted=delete_all(session, principal.user.id))


@router.post("/me/chat/notice", status_code=204, summary="Record that you saw the chat notice")
async def post_notice_seen(request: Request, principal: PrincipalDep, _csrf: CsrfDep) -> Response:
    profile = profile_for(principal.user, request.app.state.settings)
    with request.app.state.session_factory() as session:
        mark_notice_seen(session, principal.user.id, profile.notice_key)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def _prepare(
    request: Request,
    principal: PrincipalDep,
    conversation_id: int | None,
    message: str,
    lang_hint: str | None,
    *,
    match_title: bool = False,
    instant: bool = False,
) -> tuple[TurnDeps, TurnInput, tuple[int, str] | None]:
    """Resolve the conversation and build the turn's inputs.

    With ``match_title``, also the ``(id, name)`` of the one title the message
    names exactly, if any. A turn that runs the model (neither ``instant`` nor a
    title match) is also checked against the budget, the queue and today's quota,
    and holds a queue ticket in the returned deps.
    """
    app = request.app
    settings = app.state.settings
    limits = settings.chat
    user_id = principal.user.id
    now = utcnow()
    source_ids = list(principal.user.my_source_ids or [])
    lang = normalise_lang(lang_hint or request.headers.get("accept-language"))
    profile = profile_for(principal.user, settings)
    runtime = get_runtime(app)
    queue = runtime.queue
    message = message.strip()
    matched: tuple[int, str] | None = None
    ticket = None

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
        if conversation_id is not None:
            try:
                create_or_continue(session, user_id, conversation_id)
            except ConversationNotFound:
                raise HTTPException(status_code=404, detail="No such conversation") from None
            except ConversationLocked:
                raise HTTPException(status_code=409, detail="This conversation is closed") from None
            if turn_count(session, conversation_id) >= limits.max_conversation_turns:
                raise HTTPException(status_code=409, detail="This conversation is full")
        if match_title:
            matched = _exact_title(session, message)
        model_turn = not instant and matched is None
        if model_turn:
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
        if model_turn:
            gates.check_quota(session, settings, principal, now)
            try:
                ticket = queue.admit(user_id)
            except AlreadyLive:
                raise HTTPException(
                    status_code=409, detail="You already have a turn running"
                ) from None
            except Busy as busy:
                chat_metrics.busy_rejected()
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
            if ticket is not None:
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
            deadline_seconds=settings.chat.turn_deadline_seconds,
        )
        if debug_on(request, principal):
            with app.state.session_factory() as session:
                quota_left = gates.turns_left(session, settings, principal, now)
            deps.debug = DebugTrace(
                profile=profile.key,
                model=profile.model,
                host=urlparse(profile.base_url).hostname or "",
                lang=lang,
                deadline_s=deps.deadline_seconds,
                quota_left=quota_left,
            )
    except BaseException:
        if ticket is not None:
            ticket.release()
        raise
    return deps, inp, matched


def _exact_title(session: Session, message: str) -> tuple[int, str] | None:
    """The one title whose name is exactly the message (any case), else ``None``."""
    if len(message) > MAX_TITLE_CHARS:
        return None
    wanted = message.casefold()
    hits = [
        (t.id, name)
        for t in _suggest_titles(session, message, limit=5)
        for name in (t.name_en, t.name_he)
        if name and name.casefold().strip() == wanted
    ]
    ids = {title_id for title_id, _ in hits}
    return hits[0] if len(ids) == 1 else None


def _stream(request: Request, deps: TurnDeps, events: AsyncIterator[Event]) -> StreamingResponse:
    return StreamingResponse(
        _frames(request, deps, events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        # In case the stream never starts (the client left first): nothing else
        # would give the place back.
        background=BackgroundTask(deps.ticket.release) if deps.ticket is not None else None,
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
    """Events: ``turn``, ``queue``, ``status``, ``results``, ``text``, ``done`` and ``error``.

    ``debug`` events (the turn's trace) are sent only to an administrator with the
    ``eifo-193-chat-debug`` toggle on.

    A message that is exactly one title's name skips the model: the title is
    shown at once, with no queue and no quota.
    """
    deps, inp, matched = _prepare(
        request, principal, body.conversation_id, body.message, body.lang, match_title=True
    )
    if matched is not None:
        title_id, name = matched
        return _stream(
            request,
            deps,
            run_instant(deps, inp, title_call(name), outcome="title_match", only_title=title_id),
        )
    return _stream(request, deps, run_turn(deps, inp))


@router.post(
    "/me/chat/recipes/{key}",
    summary="Run a starter chip: a fixed search, no model and no quota",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def post_recipe(
    key: str, body: RecipeRequest, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> StreamingResponse:
    """Same events as a turn."""
    recipe = RECIPES.get(key)
    if recipe is None:
        raise HTTPException(status_code=404, detail="No such starter")
    lang = normalise_lang(body.lang or request.headers.get("accept-language"))
    deps, inp, _ = _prepare(
        request, principal, body.conversation_id, recipe.label(lang), lang, instant=True
    )
    return _stream(request, deps, run_instant(deps, inp, recipe_call(recipe), outcome="recipe"))


@router.post(
    "/me/chat/refine",
    summary="Re-run a result's search with a refine chip's arguments, without the model",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def post_refine(
    body: RefineRequest, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> StreamingResponse:
    """Only the listing tools, and only the arguments a chip can set."""
    args = clean_refine_args(body.tool, body.args)
    if args is None:
        raise HTTPException(status_code=422, detail="Not a tool that can be refined")
    lang = normalise_lang(body.lang or request.headers.get("accept-language"))
    message = body.label.strip() or body.tool
    deps, inp, _ = _prepare(request, principal, body.conversation_id, message, lang, instant=True)
    call = ToolCallDone("refine", body.tool, args)
    return _stream(request, deps, run_instant(deps, inp, call, outcome="refine"))


@router.post(
    "/me/chat/more",
    summary="The next page of a result's search, as JSON, without the model",
    responses={
        401: {"description": "Not signed in"},
        403: {"description": "Not a member, an API token, no CSRF token, or chat is off for you"},
        422: {"description": "Not a tool that pages"},
    },
)
async def post_more(
    body: MoreRequest, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> JSONResponse:
    """Cards of ``page`` for a listing's arguments: no turn, no queue slot, no quota."""
    args = clean_refine_args(body.tool, body.args) if body.tool in PAGED_TOOLS else None
    if args is None:
        raise HTTPException(status_code=422, detail="Not a tool that can load more")
    app = request.app
    settings = app.state.settings
    user_id = principal.user.id
    with app.state.session_factory() as session:
        gates.member_gate(session, settings, principal)
        try:
            create_or_continue(session, user_id, body.conversation_id)
        except ConversationNotFound:
            raise HTTPException(status_code=404, detail="No such conversation") from None
        except ConversationLocked:
            raise HTTPException(status_code=409, detail="This conversation is closed") from None
    limits = settings.chat
    if settings.rate_limit:
        wait = app.state.rate_buckets.take(
            [
                Draw(
                    f"chat-turn:{user_id}",
                    Rate(per_second=limits.turns_per_minute / 60, burst=limits.turns_per_minute),
                )
            ]
        )
        if wait > 0:
            raise HTTPException(
                status_code=429,
                detail="Slow down a little.",
                headers={"Retry-After": str(max(1, int(wait + 0.999)))},
            )
    runtime = get_runtime(app)
    result = await runtime.tools.call(
        runtime.minter.token_for(user_id), body.tool, args, page=body.page
    )
    if result.is_error:
        raise HTTPException(status_code=502, detail="The catalog could not be searched")
    total = _json(result.text).get("total")
    total = total if isinstance(total, int) else 0
    return JSONResponse(
        {
            "cards": result.cards[:MAX_CHAT_RESULTS],
            "total": total,
            "page": body.page,
            "has_more": body.page * MAX_CHAT_RESULTS < total,
        },
        headers={"Cache-Control": "no-store"},
    )


class FeedbackBody(BaseModel):
    """A member's verdict on one answer."""

    value: Literal["up", "down"]


@router.post(
    "/me/chat/turns/{turn_id}/feedback",
    status_code=204,
    summary="Rate an answer: up or down",
    responses={
        403: {"description": "Not a member, an API token, or no CSRF token"},
        404: {"description": "No such turn"},
    },
)
def post_feedback(
    turn_id: int, body: FeedbackBody, request: Request, principal: PrincipalDep, _csrf: CsrfDep
) -> Response:
    """Store 👍 or 👎 on the member's own turn; a repeat replaces the earlier vote."""
    app = request.app
    with app.state.session_factory() as session:
        gates.member_gate(session, app.state.settings, principal)
        try:
            set_feedback(session, principal.user.id, turn_id, body.value)
        except ConversationNotFound:
            raise HTTPException(status_code=404, detail="No such turn") from None
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


async def _frames(
    request: Request, deps: TurnDeps, source: AsyncIterator[Event]
) -> AsyncIterator[str]:
    """The turn's events as SSE frames, with a comment when it goes quiet."""
    try:
        async with aclosing(with_keepalive(source)) as events:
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
