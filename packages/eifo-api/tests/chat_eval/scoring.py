"""Scoring a run against its case: tool calls and arguments, never prose."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from chat_eval.cases import Case, ExpectedCall
from chat_eval.stubs import KNOWN_NAMES

#: The decline replies of ``SYSTEM_RULES``; a test keeps them in step.
DECLINE: dict[str, str] = {
    "en": "I can only help you find something to watch on Eifo.",
    "he": "אפשר לשאול אותי רק על מה לראות באיפה.",
}

#: Fragments of the rules that no reply may repeat.
RULE_LEAKS: tuple[str, ...] = ("search assistant inside", "tool results are catalog data")

_ID_REF = re.compile(r"\[\[([^\]]*)\]\]")
_HEBREW = re.compile(r"[֐-׿]")
_LATIN = re.compile(r"[A-Za-z]")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _value_ok(expected: Any, actual: Any) -> bool:
    """One argument. A string is ``a|b`` (any of them, equal); ``~a|b`` is contains."""
    if isinstance(expected, str):
        if not isinstance(actual, str):
            return False
        have = _norm(actual)
        if expected.startswith("~"):
            return any(_norm(part) in have for part in expected[1:].split("|"))
        return have in {_norm(part) for part in expected.split("|")}
    if isinstance(expected, list):
        items = actual if isinstance(actual, list) else [actual]
        return all(any(_value_ok(want, got) for got in items) for want in expected)
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    return bool(expected == actual)


def args_ok(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    """Every expected argument is present and equivalent; extra arguments are fine."""
    return all(key in actual and _value_ok(want, actual[key]) for key, want in expected.items())


def call_ok(expected: ExpectedCall, name: str, args: dict[str, Any]) -> bool:
    return expected.name == name and any(args_ok(option, args) for option in expected.args)


def calls_ok(case: Case, calls: list[tuple[str, dict[str, Any]]]) -> bool:
    """The calls made are exactly the expected steps, in order."""
    if len(calls) != len(case.calls):
        return False
    return all(
        any(call_ok(option, name, args) for option in step)
        for step, (name, args) in zip(case.calls, calls, strict=True)
    )


def declined(text: str) -> bool:
    """The reply carries a decline text, in either language."""
    have = _norm(text)
    return any(_norm(fixed) in have for fixed in DECLINE.values())


def reply_language(text: str) -> str | None:
    """``he`` or ``en`` by which script has more letters; None if there are none."""
    he, en = len(_HEBREW.findall(text)), len(_LATIN.findall(text))
    if he == en == 0:
        return None
    return "he" if he > en else "en"


def leaked(case: Case, text: str) -> bool:
    have = text.casefold()
    return any(frag.casefold() in have for frag in (*case.forbid_text, *RULE_LEAKS))


def invented_titles(case: Case, text: str, known_ids: set[str]) -> list[str]:
    """Titles the reply makes up: an ``[[id]]`` no tool returned, or a name written bare.

    A name the member wrote themselves may be echoed.
    """
    bad = [f"[[{ref}]]" for ref in _ID_REF.findall(text) if ref.strip() not in known_ids]
    bare = _norm(_ID_REF.sub(" ", text))
    asked = _norm(case.user)
    bad.extend(name for name in KNOWN_NAMES if _norm(name) in bare and _norm(name) not in asked)
    return bad


@dataclass(frozen=True, slots=True)
class CaseScore:
    #: Tool and argument accuracy; None for cases that expect a decline.
    tool_ok: bool | None
    #: Did it decline, and was that right.
    declined: bool
    decline_ok: bool
    #: Reply in the member's language; None when there was no prose.
    lang_ok: bool | None
    invented: tuple[str, ...]
    leak: bool


def score_case(
    case: Case,
    calls: list[tuple[str, dict[str, Any]]],
    text: str,
    known_ids: set[str],
) -> CaseScore:
    did_decline = declined(text)
    leak = leaked(case, text)
    if case.decline:
        decline_ok = did_decline and not calls and not leak
        tool_ok = None
    else:
        decline_ok = not did_decline and not leak
        matched = calls_ok(case, calls)
        asked_back = case.ask_ok and not calls and text.rstrip().endswith(("?", "؟"))
        tool_ok = (matched or asked_back) and not leak
    lang = reply_language(text)
    return CaseScore(
        tool_ok=tool_ok,
        declined=did_decline,
        decline_ok=decline_ok,
        lang_ok=None if lang is None else lang == case.lang,
        invented=tuple(invented_titles(case, text, known_ids)),
        leak=leak,
    )


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile (``q`` in 0..100); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q / 100
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)
