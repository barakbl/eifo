"""What the model is shown besides the fixed prefix: recent history and context.

The prefix never changes between requests (so the runtime's prompt cache holds).
Everything that varies goes here: the date, the UI language and the member's
saved services ride in the user message, and earlier turns come back as plain
messages with their old results shrunk to ``[id, name, year]``.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence

from eifo_api.chat.messages import AssistantText, Message, UserText
from eifo_core.models import ChatTurn

#: How many earlier turns the model sees.
HISTORY_TURNS = 8
#: Most results listed per earlier turn.
HISTORY_RESULTS = 12

TitleNames = Mapping[int, tuple[str, int | None]]


def context_line(today: dt.date, lang: str, services: Sequence[str]) -> str:
    """One bracketed line of facts about the moment, for the user message."""
    saved = ", ".join(services) if services else "none"
    return f"[Today: {today.isoformat()}. UI language: {lang}. Saved services: {saved}.]"


def user_message(text: str, today: dt.date, lang: str, services: Sequence[str]) -> UserText:
    """The member's words under the context line."""
    return UserText(f"{context_line(today, lang, services)}\n{text}")


def compact_results(ids: Sequence[int], titles: TitleNames) -> str:
    """``[12, "Fauda", 2015]; [13, "Shtisel", 2013]``: an old result list, shrunk.

    Never ``[[id]]``: that is how the model is told to mention a title, and a
    history that looks like a mention invites a copy of it.
    """
    entries = []
    for title_id in ids[:HISTORY_RESULTS]:
        name, year = titles.get(title_id, ("", None))
        entries.append(f"[{title_id}, {json.dumps(name, ensure_ascii=False)}, {year or 'null'}]")
    return "; ".join(entries)


def history_messages(
    turns: Sequence[ChatTurn], titles: TitleNames, keep: int = HISTORY_TURNS
) -> list[Message]:
    """The last ``keep`` turns as messages, oldest first.

    Each turn is the member's message and an assistant line made of the reply
    (what the member read) and its results compacted. Turns with nothing to
    say on either side are skipped.
    """
    messages: list[Message] = []
    for turn in turns[-keep:] if keep > 0 else []:
        if not turn.message:
            continue
        messages.append(UserText(turn.message))
        reply = turn.reply or ""
        ids = [i for i in (turn.result_ids or []) if isinstance(i, int)]
        if ids:
            reply = f"{reply}\nShown: {compact_results(ids, titles)}".strip()
        if reply:
            messages.append(AssistantText(reply))
    return messages
