"""Shrink a tool result before it is fed back to a slow model.

The budget applies to the text the *model* reads, never to the cards the member
sees. A slow local model reads new prompt tokens at ~10 per second, so a
1,000-token result costs ~90 s. Cutting the JSON mid-way would leave the model a
broken document, so each shape is rebuilt smaller instead, and the output is
always valid JSON.
"""

from __future__ import annotations

import json
from typing import Any

#: Keys a listing item keeps when over budget.
_ITEM_KEYS = ("id", "name", "year", "score")
#: Keys a ranked taste entry keeps.
_ENTRY_KEYS = ("name", "id", "average")
#: How many entries of each ranked group a taste profile keeps, tried in turn.
_TASTE_WIDTHS = (5, 3, 2, 1)
_LIST_KEYS = ("results", "items")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _pick(entry: Any, keys: tuple[str, ...]) -> Any:
    if not isinstance(entry, dict):
        return entry
    return {key: entry[key] for key in keys if key in entry and entry[key] is not None}


def _taste(data: dict[str, Any], width: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key in ("favourites", "dislikes") and isinstance(value, list):
            out[key] = [_pick(e, ("id", "name")) for e in value[:width]]
        elif key in ("likes", "dislikes_by") and isinstance(value, dict):
            out[key] = {
                facet: [_pick(e, _ENTRY_KEYS) for e in entries[:width]]
                for facet, entries in value.items()
                if isinstance(entries, list)
            }
        else:
            out[key] = value
    return out


def _listing(data: dict[str, Any], key: str) -> dict[str, Any]:
    items = [_pick(item, _ITEM_KEYS) for item in data[key]]
    return {**data, key: items}


def _halve(value: Any) -> Any:
    """Halve the longest list found anywhere inside the value."""
    longest: list[Any] | None = None

    def walk(node: Any) -> None:
        nonlocal longest
        if isinstance(node, list):
            if len(node) > 1 and (longest is None or len(node) > len(longest)):
                longest = node
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for child in node.values():
                walk(child)

    walk(value)
    if longest is None:
        return None
    del longest[(len(longest) + 1) // 2 :]
    return value


def compact_result(name: str, text: str, max_chars: int) -> str:
    """The tool result as the model should read it, within ``max_chars`` if it can be.

    Unchanged when the budget is 0 (unlimited), the text already fits, or it is not
    a JSON object (an error message, say).
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict):
        return text

    if name == "taste_profile":
        for width in _TASTE_WIDTHS:
            small = _dump(_taste(data, width))
            if len(small) <= max_chars:
                return small
        data = _taste(data, _TASTE_WIDTHS[-1])
    else:
        for key in _LIST_KEYS:
            if isinstance(data.get(key), list) and all(isinstance(i, dict) for i in data[key]):
                data = _listing(data, key)
                dropped = 0
                while len(_dump(data)) > max_chars and len(data[key]) > 1:
                    data[key] = data[key][:-1]
                    dropped += 1
                    data["truncated"] = dropped
                if len(_dump(data)) <= max_chars:
                    return _dump(data)
                break

    while len(_dump(data)) > max_chars:
        if _halve(data) is None:
            break
    small = _dump(data)
    if len(small) <= max_chars:
        return small
    return _dump({"note": "result too large to show; ask a narrower question", "tool": name})
