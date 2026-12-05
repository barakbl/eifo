"""Vendor-neutral message and stream types.

The turn loop and the store hold these; adapters translate to and from a
vendor's wire format and nothing outside an adapter sees that format.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class UserText:
    text: str


@dataclass(frozen=True, slots=True)
class AssistantText:
    text: str


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


Message = UserText | AssistantText | ToolCall | ToolResult


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ToolCallStart:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class ToolCallArgsDelta:
    """A fragment of the call's JSON arguments; fragments may split anywhere."""

    id: str
    delta: str


@dataclass(frozen=True, slots=True)
class ToolCallDone:
    id: str
    name: str
    args: dict[str, Any]


Part = TextDelta | ToolCallStart | ToolCallArgsDelta | ToolCallDone

StopReason = Literal["done", "tools", "length", "refused"]


@dataclass(frozen=True, slots=True)
class Usage:
    input: int = 0
    cached_read: int = 0
    cache_write: int = 0
    output: int = 0
