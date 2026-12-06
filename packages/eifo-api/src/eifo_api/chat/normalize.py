"""Fix a call's arguments before it runs, and spot the near misses.

A small model sometimes writes a genre as free text: ``query: "drama"`` matches
title *names*, not ``genres: ["Drama"]``. A query that is exactly a genre name
(English or Hebrew) is moved to ``genres``; one that merely contains a genre
word is left alone and offered as a refine chip instead.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from eifo_api.chat.wording import _GENRE_ALIASES, _GENRE_PLURALS
from eifo_core.hebrew import fold_he

#: Genre key -> the name the catalog and the tools use.
_DISPLAY: dict[str, str] = {key: key.title() for key in _GENRE_PLURALS}

_WORD = re.compile(r"[\w'-]+", re.UNICODE)


def _fold(text: str) -> str:
    return fold_he(text.casefold()).strip()


#: Folded spelling -> genre key, for every name and alias.
_NAMES: dict[str, str] = {
    **{_fold(key): key for key in _GENRE_PLURALS},
    **{_fold(alias): key for alias, key in _GENRE_ALIASES.items()},
}


def _query(args: Mapping[str, Any]) -> str | None:
    query = args.get("query")
    return query if isinstance(query, str) and query.strip() else None


def genre_from_query(tool: str, args: Mapping[str, Any]) -> tuple[dict[str, Any], str | None]:
    """The arguments to run, and a note on the rewrite (``None`` when there is none)."""
    out = dict(args)
    query = _query(args)
    if tool != "search_titles" or query is None:
        return out, None
    key = _NAMES.get(_fold(query))
    if key is None:
        return out, None
    name = _DISPLAY[key]
    del out["query"]
    existing = args.get("genres")
    genres = [g for g in existing if isinstance(g, str)] if isinstance(existing, list) else []
    if not any(_NAMES.get(_fold(g)) == key for g in genres):
        genres.append(name)
    out["genres"] = genres
    return out, f'moved query "{query.strip()}" to genres {genres}'


def genre_in_query(tool: str, args: Mapping[str, Any]) -> str | None:
    """The genre a query names among other words, else ``None``."""
    query = _query(args)
    if tool != "search_titles" or query is None or _NAMES.get(_fold(query)) is not None:
        return None
    folded = _fold(query)
    words = _WORD.findall(folded)
    # Longest spellings first, so "science fiction" wins over a shorter hit.
    for spelling in sorted(_NAMES, key=len, reverse=True):
        if " " in spelling:
            if re.search(rf"(?<!\w){re.escape(spelling)}(?!\w)", folded):
                return _DISPLAY[_NAMES[spelling]]
        elif spelling in words:
            return _DISPLAY[_NAMES[spelling]]
    return None
