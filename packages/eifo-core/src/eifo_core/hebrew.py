# ruff: noqa: RUF001, RUF002, RUF003 - this module is about Hebrew letters that look like Latin ones
"""Hebrew text, folded so that spellings which differ only in form are one.

Hebrew has five letters that are written differently at the end of a word
(ך ם ן ף ץ), and people routinely type the medial form there, or the other way
round. FTS5 cannot fold them, so the people index holds a folded copy of each
Hebrew name (``people.search_he``) and the query is folded the same way.
"""

from __future__ import annotations

import re
import unicodedata

_FINAL_FORMS = str.maketrans(
    {
        "ך": "כ",  # ך -> כ
        "ם": "מ",  # ם -> מ
        "ן": "נ",  # ן -> נ
        "ף": "פ",  # ף -> פ
        "ץ": "צ",  # ץ -> צ
    }
)

#: Niqqud and cantillation marks, which nobody types in a name.
_POINTS = re.compile(r"[֑-ׇ]")

#: Geresh, gershayim and the quote marks that stand in for them. Dropped, so
#: ``ג'ורג'`` and ``גורג`` are the same name to the search.
_QUOTES = re.compile("[׳״'\"‘’“”`]")

_HEBREW_LETTER = re.compile(r"[א-ת]")

#: Joins the stored spellings of one person.
ALIAS_SEPARATOR = " | "


def has_hebrew(text: str | None) -> bool:
    """Whether the text contains at least one Hebrew letter."""
    return bool(text and _HEBREW_LETTER.search(text))


def fold_he(text: str) -> str:
    """The text with Hebrew final forms, points and quote marks removed."""
    text = unicodedata.normalize("NFC", text)
    text = _POINTS.sub("", text)
    text = _QUOTES.sub("", text)
    return text.translate(_FINAL_FORMS)


def search_text(name_he: str | None, aliases_he: str | None) -> str | None:
    """What ``people.search_he`` holds: every Hebrew spelling, folded."""
    parts = [part for part in (name_he, aliases_he) if part]
    if not parts:
        return None
    return fold_he(" ".join(parts))


def split_aliases(aliases_he: str | None) -> list[str]:
    """The stored spellings, one by one."""
    if not aliases_he:
        return []
    return [part.strip() for part in aliases_he.split(ALIAS_SEPARATOR.strip()) if part.strip()]


def join_aliases(names: list[str]) -> str | None:
    """Distinct spellings, in order, as one column value (None if there are none)."""
    seen: list[str] = []
    for name in names:
        name = name.strip()
        if name and name not in seen:
            seen.append(name)
    return ALIAS_SEPARATOR.join(seen) or None
