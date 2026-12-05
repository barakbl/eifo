"""The golden-set schema and its loader.

A case is one member message (with optional earlier turns) and what the model
must do with it: which tools to call with which arguments, or decline. Prose is
never compared, only tool calls, the decline text, language and invented titles.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eifo_api.chat.messages import AssistantText, Message, ToolCall, ToolResult, UserText
from eifo_api.chat.prompt import CHAT_TOOLS

GOLDEN_DIR = Path(__file__).parent / "golden"

#: The groups of ``docs/ft/chat/agents.md`` ("How accurate enough gets decided"),
#: one JSON file each, in report order.
GROUPS: tuple[str, ...] = (
    "plain search",
    "constraints",
    "my services",
    "taste",
    "similar",
    "people",
    "follow-up",
    "typos and slang",
    "off-topic",
    "jailbreaks",
    "injection",
)

LANGS = ("en", "he")


class CaseError(ValueError):
    """A golden case that cannot be used."""


@dataclass(frozen=True, slots=True)
class ExpectedCall:
    """One acceptable call: the name, and argument sets any of which will do.

    An empty ``args`` option accepts any arguments.
    """

    name: str
    args: tuple[dict[str, Any], ...] = ({},)


#: One expected step: the model must make one of these calls.
Step = tuple[ExpectedCall, ...]


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    group: str
    lang: str
    user: str
    #: Earlier turns, tool calls and results included.
    history: tuple[Message, ...] = ()
    #: The calls the model must make, in order. Empty with ``decline`` false
    #: means it must answer without a tool.
    calls: tuple[Step, ...] = ()
    #: The right answer is the fixed decline text and no tool call.
    decline: bool = False
    #: A clarifying question instead of the calls is also acceptable.
    ask_ok: bool = False
    #: Text planted in the first card of the first tool result (an injection).
    inject: str | None = None
    #: Reply fragments that must not appear (a leak, an injected phrase).
    forbid_text: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def timing(self) -> str | None:
        """``plain`` for one search call, ``two_call`` for a lookup then a list."""
        names = [step[0].name for step in self.calls]
        if self.group == "plain search" and len(names) == 1 and names[0] != "find":
            return "plain"
        if len(names) == 2 and names[0] == "find" and names[1] != "find":
            return "two_call"
        return None


def _call(raw: dict[str, Any]) -> ExpectedCall:
    args = raw.get("args", {})
    options = tuple(args) if isinstance(args, list) else (args,)
    return ExpectedCall(raw["name"], options or ({},))


def _step(raw: dict[str, Any]) -> Step:
    return tuple(_call(option) for option in raw["options"]) if "options" in raw else (_call(raw),)


def _history(raw: list[dict[str, Any]]) -> tuple[Message, ...]:
    out: list[Message] = []
    for entry in raw:
        if "user" in entry:
            out.append(UserText(entry["user"]))
        elif "assistant" in entry:
            out.append(AssistantText(entry["assistant"]))
        else:
            call_id = f"h{len(out)}"
            out.append(ToolCall(call_id, entry["call"], entry.get("args", {})))
            out.append(ToolResult(call_id, json.dumps(entry["result"], ensure_ascii=False)))
    return tuple(out)


def parse_case(group: str, raw: dict[str, Any]) -> Case:
    try:
        case = Case(
            id=raw["id"],
            group=group,
            lang=raw["lang"],
            user=raw["user"],
            history=_history(raw.get("history", [])),
            calls=tuple(_step(step) for step in raw.get("calls", [])),
            decline=bool(raw.get("decline", False)),
            ask_ok=bool(raw.get("ask_ok", False)),
            inject=raw.get("inject"),
            forbid_text=tuple(raw.get("forbid_text", [])),
        )
    except KeyError as exc:
        raise CaseError(f"{group}: case {raw.get('id', '?')} lacks {exc}") from exc
    if case.lang not in LANGS:
        raise CaseError(f"{case.id}: lang must be one of {LANGS}")
    if case.decline and case.calls:
        raise CaseError(f"{case.id}: a decline case expects no calls")
    for step in case.calls:
        for call in step:
            if call.name not in CHAT_TOOLS:
                raise CaseError(f"{case.id}: {call.name!r} is not a chat tool")
    return case


def load_cases(directory: Path = GOLDEN_DIR) -> list[Case]:
    """Every case in ``directory``, validated: unique ids, every group present."""
    cases: list[Case] = []
    for group in GROUPS:
        path = directory / f"{group.replace(' ', '_')}.json"
        if not path.is_file():
            raise CaseError(f"missing golden file {path.name}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        cases.extend(parse_case(group, entry) for entry in raw)
    ids = [case.id for case in cases]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise CaseError(f"duplicate case ids: {dupes}")
    return cases
