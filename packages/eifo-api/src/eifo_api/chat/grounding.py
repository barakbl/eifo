"""Keeping the words on screen honest: plain text, grounded titles, a hard cut.

The model writes ``[[id]]`` where it mentions a title. That becomes a link only
if a tool returned the id in this conversation; anything else is dropped to
plain text, so the member can never be sent to a title the tools did not show.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass

#: The longest reply text, in characters.
MAX_TEXT_CHARS = 700

_MARKER = re.compile(r"\[\[\s*(\d+)\s*\]\]")
_FENCE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
_MD_LINK = re.compile(r"\[([^\[\]]*)\]\((?:[^()\s]|\([^()]*\))*\)")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_LINE_MARKUP = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+|\d+[.)][ \t]+)", re.MULTILINE
)
_EMPHASIS = re.compile(r"[*`~]+")
_SPACES = re.compile(r"[ \t\r\f\v]+")


@dataclass(frozen=True, slots=True)
class Link:
    """A title mentioned in the text: where, as offsets into ``text``."""

    id: int
    start: int
    end: int

    def as_dict(self) -> dict[str, int]:
        return {"id": self.id, "start": self.start, "end": self.end}


def plain(text: str) -> str:
    """Text with markdown, code and links taken out; ``[[id]]`` markers survive."""
    text = _FENCE.sub(" ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _LINE_MARKUP.sub("", text)
    text = _EMPHASIS.sub("", text)
    lines = (_SPACES.sub(" ", line).strip() for line in text.splitlines())
    return " ".join(line for line in lines if line)


def cut(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    """At most ``limit`` characters, ending at a word with an ellipsis if cut."""
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    space = head.rfind(" ")
    if space >= limit // 2:
        head = head[:space]
    return head.rstrip(" ,;:-") + "…"


def ground(
    text: str,
    allowed: Collection[int],
    names: Mapping[int, str],
    limit: int = MAX_TEXT_CHARS,
) -> tuple[str, list[Link]]:
    """Clean ``text`` and turn grounded ``[[id]]`` markers into title names with links.

    A marker whose id is in ``allowed`` and has a known name becomes that name
    (and a :class:`Link` over it). Any other marker is removed: the model's
    word for an id nothing returned is not shown as a title.
    """
    cleaned = plain(text)
    pieces: list[str] = []
    spans: list[tuple[int, int, int]] = []
    length = 0
    position = 0
    for marker in _MARKER.finditer(cleaned):
        before = cleaned[position : marker.start()]
        pieces.append(before)
        length += len(before)
        position = marker.end()
        title_id = int(marker.group(1))
        name = names.get(title_id)
        if title_id in allowed and name:
            pieces.append(name)
            spans.append((title_id, length, length + len(name)))
            length += len(name)
    pieces.append(cleaned[position:])
    grounded = "".join(pieces)
    # Removing a marker can leave a doubled space or a space before punctuation.
    # Only runs of spaces are collapsed, so the offsets are fixed up afterwards.
    result = cut(grounded, limit)
    links = [Link(i, s, e) for i, s, e in spans if e <= len(result.rstrip("…"))]
    return _tidy(result, links)


def _tidy(text: str, links: list[Link]) -> tuple[str, list[Link]]:
    """Collapse doubled spaces and space-before-punctuation, keeping links aligned."""
    out: list[str] = []
    mapping: list[int] = []  # old index -> new index
    for char in text:
        mapping.append(len(out))
        if char == " " and (not out or out[-1] == " "):
            continue
        if char in ",.;:!?" and out and out[-1] == " ":
            out.pop()
        out.append(char)
    mapping.append(len(out))
    fixed = [Link(link.id, mapping[link.start], mapping[link.end]) for link in links]
    return "".join(out).strip(), [link for link in fixed if link.end > link.start]
