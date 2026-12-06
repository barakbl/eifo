"""The debug trace of a chat turn: what the model was asked, what the tools returned, why it ended.

Only built for an administrator with the ``eifo-193-chat-debug`` toggle on (see
``routers/chat.py``); everywhere else ``TurnDeps.debug`` is ``None`` and none of
this runs. The trace holds the member's own query and the public catalog, never
a key, a token, a header or the system prompt (only its size and hash).

Each ``DebugTrace`` method records one point of the turn and returns the
``DebugEvent`` to stream for it. ``as_json`` is what is stored: the same data,
shrunk to ``TRACE_CAP_BYTES``.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, ClassVar

#: A model's raw reply text is cut to this many characters.
RAW_TEXT_CAP = 2000
#: A tool's result text is cut to this many characters.
RESULT_CAP = 4000
#: The stored trace of one turn is cut to about this many bytes.
TRACE_CAP_BYTES = 64 * 1024
#: Titles named in a tool's summary.
MAX_NAMED = 5


def clip(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters, ending in an ellipsis when cut."""
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


@dataclass(frozen=True, slots=True)
class DebugEvent:
    """One point of the trace, streamed live. ``kind``: turn, step, tool or end."""

    name: ClassVar[str] = "debug"
    kind: str
    payload: dict[str, Any]

    def data(self) -> dict[str, Any]:
        return {"kind": self.kind, **self.payload}


def _size(trace: dict[str, Any]) -> int:
    return len(json.dumps(trace, ensure_ascii=False, separators=(",", ":")).encode())


def _summary(text: str) -> tuple[dict[str, int], list[str]]:
    """How many of each kind a JSON result holds, and a few title names with their ids."""
    try:
        loaded = json.loads(text)
    except ValueError:
        return {}, []
    if not isinstance(loaded, dict):
        return {}, []
    counts = {k: len(v) for k, v in loaded.items() if isinstance(v, list)}
    named: list[str] = []
    for found in (loaded.get("titles") or [])[:MAX_NAMED]:
        if isinstance(found, dict) and found.get("id") is not None:
            name = found.get("name") or found.get("name_he") or ""
            named.append(f"{name} ({found['id']})")
    return counts, named


@dataclass(slots=True)
class DebugTrace:
    """What one turn did, collected as it runs."""

    profile: str
    model: str
    host: str
    lang: str
    deadline_s: float
    quota_left: int | None = None
    turn: dict[str, Any] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    end: dict[str, Any] | None = None

    def begin(self, *, ms_queued: int, prefix: str | None, tools_offered: int = 0) -> DebugEvent:
        self.turn = {
            "profile": self.profile,
            "model": self.model,
            "host": self.host,
            "lang": self.lang,
            "quota_left": self.quota_left,
            "ms_queued": ms_queued,
            "cached_warm": None,
            "deadline_s": self.deadline_s,
            "tools_offered": tools_offered,
        }
        if prefix is not None:
            self.turn["prefix_chars"] = len(prefix)
            self.turn["prefix_tokens_est"] = len(prefix) // 4
            self.turn["prefix_hash"] = hashlib.sha256(prefix.encode()).hexdigest()[:16]
        return DebugEvent("turn", dict(self.turn))

    def step(
        self,
        n: int,
        *,
        messages: int,
        tools: int,
        max_tokens: int | None,
        explain: bool,
        text: str,
        calls: list[dict[str, Any]],
        finish: str,
        input_tokens: int,
        cached_tokens: int,
        output_tokens: int,
        ms: int,
    ) -> DebugEvent:
        if not self.steps and self.turn:
            self.turn["cached_warm"] = cached_tokens > 0
        entry = {
            "n": n,
            "request": {
                "messages": messages,
                "tools": tools,
                "max_tokens": max_tokens,
                "explain": explain,
            },
            "reply": {
                "text": clip(text, RAW_TEXT_CAP),
                "text_chars": len(text),
                "calls": calls,
                "finish": finish,
            },
            "tokens": {"input": input_tokens, "cached": cached_tokens, "output": output_tokens},
            "ms": ms,
        }
        self.steps.append(entry)
        return DebugEvent("step", entry)

    def tool(
        self,
        step: int,
        *,
        call_id: str,
        name: str,
        args: dict[str, Any],
        text: str,
        is_error: bool,
        card_ids: list[int],
        listing: bool,
        added: list[int],
        ms: int,
        rewritten: str | None = None,
    ) -> DebugEvent:
        counts, named = _summary(text)
        entry = {
            "step": step,
            "id": call_id,
            "name": name,
            "args": args,
            "ms": ms,
            "is_error": is_error,
            "result": clip(text, RESULT_CAP),
            "result_chars": len(text),
            "counts": counts,
            "titles": named,
            "cards": len(card_ids),
            "card_ids": card_ids,
            "role": "listing" if listing else "lookup",
            "added": added,
        }
        if rewritten:
            # The args above are the ones run; this says what the model wrote instead.
            entry["rewritten"] = rewritten
        self.tools.append(entry)
        return DebugEvent("tool", entry)

    def finish(self, outcome: str, why: str, ms: int) -> DebugEvent:
        self.end = {"outcome": outcome, "why": why, "ms": ms}
        return DebugEvent("end", dict(self.end))

    def as_json(self) -> dict[str, Any]:
        """The stored trace, at most ``TRACE_CAP_BYTES``: results are cut first, then replies."""
        trace: dict[str, Any] = copy.deepcopy(
            {"turn": self.turn, "steps": self.steps, "tools": self.tools, "end": self.end}
        )
        if _size(trace) <= TRACE_CAP_BYTES:
            return trace
        trace["truncated"] = True
        limit = RESULT_CAP
        while limit > 0 and _size(trace) > TRACE_CAP_BYTES:
            limit //= 2
            for row in trace["tools"]:
                row["result"] = clip(row["result"], limit)
        limit = RAW_TEXT_CAP
        while limit > 0 and _size(trace) > TRACE_CAP_BYTES:
            limit //= 2
            for step in trace["steps"]:
                step["reply"]["text"] = clip(step["reply"]["text"], limit)
        if _size(trace) > TRACE_CAP_BYTES:
            # Last resort: the arguments and the id lists, which are the rest of the bulk.
            for row in trace["tools"]:
                row["args"] = {}
                row["card_ids"] = row["card_ids"][:20]
                row["added"] = row["added"][:20]
            for step in trace["steps"]:
                step["reply"]["calls"] = [
                    {"id": c["id"], "name": c["name"]} for c in step["reply"]["calls"]
                ]
        return trace
