"""Storage for chat: conversations, turns and the day's usage.

Plain functions over a ``Session``, like ``eifo_api.sessions``. Every read and
delete takes the member's ``user_id`` and filters on it, so another member's
conversation is indistinguishable from one that does not exist.

Privacy: nothing here logs a message or a reply, only ids and counts.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from eifo_core.models import ChatConversation, ChatTurn, ChatUsageDay, User
from eifo_core.types import utcnow

logger = logging.getLogger("eifo.api.chat")

#: Conversations are deleted this long after their last turn.
RETENTION = dt.timedelta(days=30)
#: Quota days are counted in Israel's time, not UTC.
USAGE_TZ = ZoneInfo("Asia/Jerusalem")
TITLE_MAX_LENGTH = 200


class ConversationNotFound(LookupError):  # noqa: N818 - reads as the domain condition
    """No such conversation for this member (missing, or somebody else's)."""


class ConversationLocked(RuntimeError):  # noqa: N818
    """The conversation takes no further turns."""


def jerusalem_day(now: dt.datetime | None = None) -> dt.date:
    """The Asia/Jerusalem calendar date of a moment (naive times are UTC)."""
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(USAGE_TZ).date()


def _title_from(message: str) -> str:
    text = " ".join(message.split())
    if len(text) <= TITLE_MAX_LENGTH:
        return text
    return text[: TITLE_MAX_LENGTH - 1] + "…"


def _owned(session: Session, user_id: int, conversation_id: int) -> ChatConversation | None:
    return session.scalars(
        select(ChatConversation).where(
            ChatConversation.id == conversation_id,
            ChatConversation.user_id == user_id,
        )
    ).first()


def owned_conversation(
    session: Session, user_id: int, conversation_id: int
) -> ChatConversation | None:
    """The member's conversation, or None (missing, or somebody else's)."""
    return _owned(session, user_id, conversation_id)


def create_or_continue(
    session: Session,
    user_id: int,
    conversation_id: int | None = None,
    *,
    now: dt.datetime | None = None,
) -> ChatConversation:
    """A new conversation, or the member's existing one.

    Raises:
        ConversationNotFound: the id is missing or belongs to another member.
        ConversationLocked: the conversation takes no further turns.
    """
    moment = now or utcnow()
    if conversation_id is None:
        # The API runs no scheduler, so a long-lived process tidies as it goes.
        try:
            purge_expired(session, now=moment)
        except Exception:
            session.rollback()
            logger.exception("chat purge failed")
        created = ChatConversation(user_id=user_id, created_at=moment, last_turn_at=moment)
        session.add(created)
        session.commit()
        return created

    existing = _owned(session, user_id, conversation_id)
    if existing is None:
        raise ConversationNotFound(conversation_id)
    if existing.locked:
        raise ConversationLocked(conversation_id)
    return existing


def append_turn(
    session: Session,
    conversation: ChatConversation,
    *,
    now: dt.datetime | None = None,
    **fields: Any,
) -> ChatTurn:
    """Store one turn and move the conversation's last turn to now.

    ``fields`` are ``ChatTurn`` columns (``message``, ``reply``, ``outcome``...).
    The conversation's title is taken from its first message.
    """
    moment = now or utcnow()
    turn = ChatTurn(
        conversation_id=conversation.id,
        user_id=conversation.user_id,
        created_at=moment,
        **fields,
    )
    session.add(turn)
    conversation.last_turn_at = moment
    message = fields.get("message")
    if not conversation.title and isinstance(message, str):
        conversation.title = _title_from(message)
    session.commit()
    logger.info("chat turn %s stored in conversation %s", turn.id, conversation.id)
    return turn


def record_usage(
    session: Session,
    user_id: int,
    *,
    turns: int = 0,
    declines: int = 0,
    cost_micro_usd: int = 0,
    now: dt.datetime | None = None,
) -> ChatUsageDay:
    """Add to the member's usage for today (Asia/Jerusalem), creating the day."""
    day = jerusalem_day(now)
    row = session.get(ChatUsageDay, (user_id, day))
    if row is None:
        row = ChatUsageDay(user_id=user_id, day=day, turns=0, declines=0, cost_micro_usd=0)
        session.add(row)
    row.turns += turns
    row.declines += declines
    row.cost_micro_usd += cost_micro_usd
    session.commit()
    return row


def usage_for_day(
    session: Session, user_id: int, *, now: dt.datetime | None = None
) -> ChatUsageDay | None:
    """The member's usage row for today, if any."""
    return session.get(ChatUsageDay, (user_id, jerusalem_day(now)))


def list_conversations(session: Session, user_id: int) -> list[ChatConversation]:
    """The member's conversations, most recently active first."""
    return list(
        session.scalars(
            select(ChatConversation)
            .where(ChatConversation.user_id == user_id)
            .order_by(ChatConversation.last_turn_at.desc(), ChatConversation.id.desc())
        )
    )


def replay(session: Session, user_id: int, conversation_id: int) -> list[ChatTurn]:
    """The turns of one of the member's conversations, oldest first.

    Raises:
        ConversationNotFound: the id is missing or belongs to another member.
    """
    if _owned(session, user_id, conversation_id) is None:
        raise ConversationNotFound(conversation_id)
    return list(
        session.scalars(
            select(ChatTurn)
            .where(ChatTurn.conversation_id == conversation_id, ChatTurn.user_id == user_id)
            .order_by(ChatTurn.id)
        )
    )


def set_feedback(session: Session, user_id: int, turn_id: int, value: str) -> None:
    """Record the member's 👍 (``up``) or 👎 (``down``) on one of their own turns.

    A later vote replaces the earlier one.

    Raises:
        ConversationNotFound: no such turn for this member (missing, or somebody else's).
    """
    turn = session.scalars(
        select(ChatTurn).where(ChatTurn.id == turn_id, ChatTurn.user_id == user_id)
    ).first()
    if turn is None:
        raise ConversationNotFound(turn_id)
    turn.feedback = value
    session.commit()


def delete_conversation(session: Session, user_id: int, conversation_id: int) -> bool:
    """Delete one of the member's conversations; False if there is no such one."""
    conversation = _owned(session, user_id, conversation_id)
    if conversation is None:
        return False
    session.delete(conversation)
    session.commit()
    logger.info("chat conversation %s deleted", conversation_id)
    return True


def delete_all(session: Session, user_id: int) -> int:
    """Delete every conversation of the member; returns how many."""
    ids = list(
        session.scalars(select(ChatConversation.id).where(ChatConversation.user_id == user_id))
    )
    _delete_conversations(session, ids)
    logger.info("chat: deleted %d conversations of a member", len(ids))
    return len(ids)


def notice_seen(session: Session, user_id: int, notice_key: str) -> bool:
    """Whether the member acknowledged the notice for this profile key."""
    user = session.get(User, user_id)
    return user is not None and user.chat_notice_key == notice_key


def mark_notice_seen(session: Session, user_id: int, notice_key: str) -> None:
    """Record that the member saw the notice for this profile key (idempotent)."""
    user = session.get(User, user_id)
    if user is None:
        return
    if user.chat_notice_key != notice_key:
        user.chat_notice_key = notice_key
        session.commit()


def purge_expired(
    session: Session,
    *,
    now: dt.datetime | None = None,
    max_age: dt.timedelta = RETENTION,
) -> int:
    """Delete conversations whose last turn is older than ``max_age``, with their turns."""
    cutoff = (now or utcnow()) - max_age
    ids = list(
        session.scalars(select(ChatConversation.id).where(ChatConversation.last_turn_at < cutoff))
    )
    _delete_conversations(session, ids)
    if ids:
        logger.info("chat: purged %d conversations older than %s", len(ids), max_age)
    return len(ids)


def _delete_conversations(session: Session, ids: list[int]) -> None:
    """Delete conversations and their turns explicitly, whatever the pragma says."""
    if not ids:
        return
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        session.execute(delete(ChatTurn).where(ChatTurn.conversation_id.in_(chunk)))
        session.execute(delete(ChatConversation).where(ChatConversation.id.in_(chunk)))
    session.commit()
    session.expire_all()


#: Turns the model never saw and that cost the member nothing: they neither fill a
#: conversation nor break a run of declines.
#: ("timeout" is not free: the model did run, and for the whole timeout.)
FREE_OUTCOMES = ("busy", "unavailable")


def lock_on_decline_streak(session: Session, conversation: ChatConversation, streak: int) -> bool:
    """Lock the conversation when its last ``streak`` turns were all declined.

    Returns whether it is locked now. Call after the turn is stored.
    """
    outcomes = list(
        session.scalars(
            select(ChatTurn.outcome)
            .where(
                ChatTurn.conversation_id == conversation.id,
                ChatTurn.outcome.not_in(FREE_OUTCOMES),
            )
            .order_by(ChatTurn.id.desc())
            .limit(streak)
        )
    )
    if len(outcomes) == streak and all(o == "declined" for o in outcomes):
        conversation.locked = True
        session.commit()
        logger.info("chat conversation %s locked after %d declines", conversation.id, streak)
    return bool(conversation.locked)


def turn_count(session: Session, conversation_id: int) -> int:
    """How many turns a conversation holds (not counting busy or unavailable ones)."""
    return (
        session.scalar(
            select(func.count())
            .select_from(ChatTurn)
            .where(
                ChatTurn.conversation_id == conversation_id,
                ChatTurn.outcome.not_in(FREE_OUTCOMES),
            )
        )
        or 0
    )


def month_start(now: dt.datetime | None = None) -> dt.date:
    """The first day (Asia/Jerusalem) of the month containing ``now``."""
    return jerusalem_day(now).replace(day=1)


def month_spend_micro_usd(session: Session, *, now: dt.datetime | None = None) -> int:
    """What every member's turns cost so far this month (Asia/Jerusalem)."""
    total = session.scalar(
        select(func.coalesce(func.sum(ChatUsageDay.cost_micro_usd), 0)).where(
            ChatUsageDay.day >= month_start(now)
        )
    )
    return int(total or 0)
