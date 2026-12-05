"""Chat for administrators: aggregates and the per-member quota. Never text.

Nothing here reads or returns a message, a reply or a tool call: the queries
select only the day, the outcome, the timings and the feedback of turns, and
the members list holds an email and numbers. Behind the same ``eifo-193-chat``
toggle as the member routes.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from eifo_api import members
from eifo_api.chat import gates
from eifo_api.chat.profiles import profile_for
from eifo_api.chat.runtime import get_runtime
from eifo_api.chat.store import jerusalem_day
from eifo_api.deps import AdminDep, CsrfDep, SessionDep, SettingsDep
from eifo_api.metrics import chat as chat_metrics
from eifo_api.routers.chat import require_chat_on
from eifo_core.models import ChatTurn, ChatUsageDay, User
from eifo_core.types import utcnow

router = APIRouter(prefix="/admin/chat", tags=["admin"], dependencies=[Depends(require_chat_on)])

#: The most turns a day an override can allow.
MAX_QUOTA = 10_000
#: How long to wait for the runtime's health answer.
PROBE_SECONDS = 3.0


class Spread(BaseModel):
    """A distribution of seconds."""

    count: int = 0
    p50: float | None = None
    p95: float | None = None


class DayOut(BaseModel):
    day: dt.date
    outcomes: dict[str, int]


class FeedbackOut(BaseModel):
    up: int = 0
    down: int = 0
    #: up / (up + down), or None with no votes.
    up_rate: float | None = None


class ChatOverview(BaseModel):
    """Numbers only."""

    days: int
    profile: str
    profile_label: str
    runtime_up: bool
    queue_running: int
    queue_waiting: int
    #: Since the API last restarted (counted in memory).
    busy_rejections_since_restart: int
    turns: int
    per_day: list[DayOut]
    first_cards_seconds: Spread
    done_seconds: Spread
    queue_wait_seconds: Spread
    feedback: FeedbackOut


class ChatMemberOut(BaseModel):
    user_id: int
    email: str
    #: The administrator's override: null is the default, 0 blocks.
    override: int | None
    #: What applies today.
    quota: int
    turns_today: int


class QuotaBody(BaseModel):
    #: Turns a day; 0 blocks the member; null goes back to the default.
    quota: int | None = Field(default=None, ge=0, le=MAX_QUOTA)


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def spread(milliseconds: list[int | None]) -> Spread:
    seconds = [m / 1000 for m in milliseconds if m is not None]
    return Spread(count=len(seconds), p50=percentile(seconds, 0.5), p95=percentile(seconds, 0.95))


@router.get("/overview", response_model=ChatOverview, summary="Chat in numbers, no text")
async def overview(
    request: Request,
    _admin: AdminDep,
    session: SessionDep,
    settings: SettingsDep,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> ChatOverview:
    """Turns per day by outcome, timings, queue waits, 👍 rate and the runtime's state."""
    now = utcnow()
    since = now - dt.timedelta(days=days)
    rows = session.execute(
        select(
            ChatTurn.created_at,
            ChatTurn.outcome,
            ChatTurn.ms_first_cards,
            ChatTurn.ms_done,
            ChatTurn.ms_queued,
            ChatTurn.feedback,
        ).where(ChatTurn.created_at >= since)
    ).all()
    per_day: dict[dt.date, dict[str, int]] = {}
    first_cards: list[int | None] = []
    done: list[int | None] = []
    queued: list[int | None] = []
    up = down = 0
    for created, outcome, ms_first, ms_done, ms_queued, feedback in rows:
        outcomes = per_day.setdefault(jerusalem_day(created), {})
        outcomes[outcome or "unknown"] = outcomes.get(outcome or "unknown", 0) + 1
        # A turn the model never ran has no timings worth counting.
        if outcome not in ("busy", "unavailable"):
            first_cards.append(ms_first)
            done.append(ms_done)
        queued.append(ms_queued)
        up += feedback == "up"
        down += feedback == "down"
    profile = profile_for(None, settings)
    runtime = get_runtime(request.app)
    try:
        with anyio.fail_after(PROBE_SECONDS):
            runtime_up = await runtime.available(profile)
    except TimeoutError:
        runtime_up = False
    return ChatOverview(
        days=days,
        profile=profile.key,
        profile_label=profile.label,
        runtime_up=runtime_up,
        queue_running=runtime.queue.running,
        queue_waiting=runtime.queue.waiting,
        busy_rejections_since_restart=chat_metrics.busy_rejections(),
        turns=len(rows),
        per_day=[DayOut(day=day, outcomes=per_day[day]) for day in sorted(per_day)],
        first_cards_seconds=spread(first_cards),
        done_seconds=spread(done),
        queue_wait_seconds=spread(queued),
        feedback=FeedbackOut(up=up, down=down, up_rate=(up / (up + down)) if up + down else None),
    )


@router.get("/members", response_model=list[ChatMemberOut], summary="Members and their chat quota")
def chat_members(
    _admin: AdminDep, session: SessionDep, settings: SettingsDep
) -> list[ChatMemberOut]:
    """Accounts that may chat, with the override and today's use. No text."""
    now = utcnow()
    today = jerusalem_day(now)
    used = {
        user_id: turns
        for user_id, turns in session.execute(
            select(ChatUsageDay.user_id, ChatUsageDay.turns).where(ChatUsageDay.day == today)
        )
    }
    out: list[ChatMemberOut] = []
    for user in session.scalars(select(User).where(User.email.is_not(None)).order_by(User.email)):
        email = user.email or ""
        admin = settings.is_admin(email) or members.is_admin(session, settings, email)
        if not (admin or members.find(session, email) is not None):
            continue
        out.append(
            ChatMemberOut(
                user_id=user.id,
                email=email,
                override=user.chat_quota_override,
                quota=gates.quota_for(user.chat_quota_override, admin, settings),
                turns_today=used.get(user.id, 0),
            )
        )
    return out


@router.put(
    "/members/{user_id}/quota",
    response_model=ChatMemberOut,
    summary="Set a member's daily chat turns; 0 blocks them, null resets",
)
def set_quota(
    user_id: int,
    body: QuotaBody,
    _admin: AdminDep,
    _csrf: CsrfDep,
    session: SessionDep,
    settings: SettingsDep,
) -> ChatMemberOut:
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="No such member")
    user.chat_quota_override = body.quota
    session.commit()
    email = user.email or ""
    admin = settings.is_admin(email) or members.is_admin(session, settings, email)
    usage = session.get(ChatUsageDay, (user.id, jerusalem_day(utcnow())))
    return ChatMemberOut(
        user_id=user.id,
        email=email,
        override=user.chat_quota_override,
        quota=gates.quota_for(user.chat_quota_override, admin, settings),
        turns_today=usage.turns if usage is not None else 0,
    )
