"""Who may take a chat turn, and how many: the checks before a stream starts.

Each raises ``HTTPException`` with the status ``docs/ft/chat/api.md`` names, so
the router only calls them in order. The clock is always passed in.
"""

from __future__ import annotations

import datetime as dt

from fastapi import HTTPException
from sqlalchemy.orm import Session

from eifo_api import members
from eifo_api.chat.store import USAGE_TZ, jerusalem_day, usage_for_day
from eifo_api.deps import Principal
from eifo_core.settings import Settings


def member_gate(session: Session, settings: Settings, principal: Principal) -> None:
    """Browser sessions of allow-listed members (or administrators) only."""
    if principal.via_token:
        raise HTTPException(status_code=403, detail="Chat is for the web app, not API tokens.")
    if principal.is_admin or members.find(session, principal.user.email) is not None:
        return
    if settings.is_admin(principal.user.email):
        return
    raise HTTPException(status_code=403, detail="Chat is for members.")


def quota_for(override: int | None, is_admin: bool, settings: Settings) -> int:
    """Turns allowed per day: the member's override (0 blocks), else the default."""
    if override is not None:
        return override
    return settings.chat.admin_daily_turns if is_admin else settings.chat.daily_turns


def next_midnight(now: dt.datetime) -> dt.datetime:
    """The next midnight in Asia/Jerusalem, as an aware UTC moment."""
    day = jerusalem_day(now) + dt.timedelta(days=1)
    return dt.datetime.combine(day, dt.time.min, tzinfo=USAGE_TZ).astimezone(dt.UTC)


def seconds_to_midnight(now: dt.datetime) -> int:
    moment = now if now.tzinfo is not None else now.replace(tzinfo=dt.UTC)
    return max(1, int((next_midnight(moment) - moment).total_seconds()))


def turns_used(session: Session, user_id: int, now: dt.datetime) -> int:
    """Today's turns, with each declined one counted twice."""
    usage = usage_for_day(session, user_id, now=now)
    return 0 if usage is None else usage.turns + usage.declines


def check_quota(
    session: Session, settings: Settings, principal: Principal, now: dt.datetime
) -> int:
    """Raise unless the member has a turn left today; returns how many remain after this one."""
    quota = quota_for(principal.user.chat_quota_override, principal.is_admin, settings)
    if quota <= 0:
        raise HTTPException(status_code=403, detail="Chat is off for you.")
    used = turns_used(session, principal.user.id, now)
    if used >= quota:
        raise HTTPException(
            status_code=429,
            detail="You have used today's chat turns. They come back at midnight.",
            headers={"Retry-After": str(seconds_to_midnight(now))},
        )
    return quota - used - 1


def turns_left(session: Session, settings: Settings, principal: Principal, now: dt.datetime) -> int:
    quota = quota_for(principal.user.chat_quota_override, principal.is_admin, settings)
    return max(0, quota - turns_used(session, principal.user.id, now))


def can_chat(session: Session, settings: Settings, principal: Principal) -> bool:
    """Whether this caller may send a turn at all: a member's browser session with a quota."""
    try:
        member_gate(session, settings, principal)
    except HTTPException:
        return False
    return quota_for(principal.user.chat_quota_override, principal.is_admin, settings) > 0
