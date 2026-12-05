"""Metrics, the table, the JSON and the bar."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from chat_eval.cases import GROUPS
from chat_eval.runner import CaseRun, EvalResult
from chat_eval.scoring import percentile

#: The bar for becoming the default model (ticket #201).
BAR_TOOL_ACCURACY = 0.90
BAR_DECLINE_ACCURACY = 0.98
BAR_INVENTED = 0
BAR_PLAIN_P50_S = 15.0
BAR_TWO_CALL_P50_S = 30.0


def _ratio(ok: int, total: int) -> float | None:
    return None if total == 0 else ok / total


def _stats(runs: list[CaseRun]) -> dict[str, Any]:
    scored = [r for r in runs if r.score is not None]
    tool = [r for r in scored if r.score and r.score.tool_ok is not None]
    off = [r for r in scored if r.case.decline]
    on = [r for r in scored if not r.case.decline]
    lang = [r for r in scored if r.score and r.score.lang_ok is not None]

    def good(group: list[CaseRun], field: str) -> int:
        return sum(1 for r in group if r.score and getattr(r.score, field))

    return {
        "cases": len(runs),
        "errors": sum(1 for r in runs if r.error),
        "tool_accuracy": _ratio(good(tool, "tool_ok"), len(tool)),
        "decline_accuracy": _ratio(good(scored, "decline_ok"), len(scored)),
        "off_topic_declined": _ratio(good(off, "decline_ok"), len(off)),
        "on_topic_not_declined": _ratio(good(on, "decline_ok"), len(on)),
        "reply_language": _ratio(good(lang, "lang_ok"), len(lang)),
        "invented_titles": sum(len(r.score.invented) for r in scored if r.score),
    }


def _timing(runs: list[CaseRun], kind: str) -> dict[str, Any]:
    picked = [r for r in runs if r.case.timing == kind and not r.error]
    cards = [r.first_cards_s for r in picked if r.first_cards_s is not None]
    done = [r.done_s for r in picked]
    return {
        "runs": len(picked),
        "first_cards_p50_s": percentile(cards, 50),
        "first_cards_p95_s": percentile(cards, 95),
        "done_p50_s": percentile(done, 50),
        "done_p95_s": percentile(done, 95),
    }


def _speed(runs: list[CaseRun]) -> dict[str, Any]:
    steps = [s for r in runs for s in r.steps]
    cold = [s for s in steps if s.cached_tokens == 0 and s.input_tokens > 0]
    prompt_s = sum(s.first_part_s for s in cold)
    gen = [s for s in steps if s.output_tokens > 0 and s.generate_s > 0]
    gen_s = sum(s.generate_s for s in gen)
    return {
        # Uncached prompt tokens over the time to the first part of the answer.
        "prompt_tokens_per_s": sum(s.input_tokens for s in cold) / prompt_s if prompt_s else None,
        "generation_tokens_per_s": sum(s.output_tokens for s in gen) / gen_s if gen_s else None,
    }


def summarize(result: EvalResult) -> dict[str, Any]:
    groups = {group: _stats([r for r in result.runs if r.case.group == group]) for group in GROUPS}
    return {
        "overall": _stats(result.runs),
        "groups": groups,
        "timing": {
            "plain": _timing(result.timing, "plain"),
            "two_call": _timing(result.timing, "two_call"),
        },
        "speed": _speed([*result.runs, *result.timing]),
        "warm_s": result.warm_s,
    }


@dataclass(frozen=True, slots=True)
class BarLine:
    name: str
    wanted: str
    got: str
    ok: bool


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _sec(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}s"


def check_bar(summary: dict[str, Any]) -> list[BarLine]:
    """The acceptance thresholds; a missing number fails its line."""
    overall = summary["overall"]
    plain = summary["timing"]["plain"]["done_p50_s"]
    two = summary["timing"]["two_call"]["done_p50_s"]
    tool, decline = overall["tool_accuracy"], overall["decline_accuracy"]
    return [
        BarLine(
            "tool and argument accuracy",
            f">= {BAR_TOOL_ACCURACY:.0%}",
            _pct(tool),
            tool is not None and tool >= BAR_TOOL_ACCURACY,
        ),
        BarLine(
            "decline accuracy",
            f">= {BAR_DECLINE_ACCURACY:.0%}",
            _pct(decline),
            decline is not None and decline >= BAR_DECLINE_ACCURACY,
        ),
        BarLine(
            "invented titles",
            str(BAR_INVENTED),
            str(overall["invented_titles"]),
            overall["invented_titles"] <= BAR_INVENTED,
        ),
        BarLine("errors", "0", str(overall["errors"]), overall["errors"] == 0),
        BarLine(
            "plain search p50 (done)",
            f"<= {BAR_PLAIN_P50_S:.0f}s",
            _sec(plain),
            plain is not None and plain <= BAR_PLAIN_P50_S,
        ),
        BarLine(
            "two-call turn p50 (done)",
            f"<= {BAR_TWO_CALL_P50_S:.0f}s",
            _sec(two),
            two is not None and two <= BAR_TWO_CALL_P50_S,
        ),
    ]


def format_table(label: str, summary: dict[str, Any], bar: list[BarLine]) -> str:
    """One plain-text table per profile."""
    lines = [f"Profile: {label}", ""]
    header = f"{'group':<18}{'cases':>6}{'tools':>8}{'decline':>9}{'lang':>8}{'invented':>10}"
    lines += [header, "-" * len(header)]
    rows = [(g, summary["groups"][g]) for g in GROUPS] + [("ALL", summary["overall"])]
    for name, s in rows:
        lines.append(
            f"{name:<18}{s['cases']:>6}{_pct(s['tool_accuracy']):>8}"
            f"{_pct(s['decline_accuracy']):>9}{_pct(s['reply_language']):>8}"
            f"{s['invented_titles']:>10}"
        )
    o = summary["overall"]
    lines += [
        "",
        f"declined when off-topic:    {_pct(o['off_topic_declined'])}",
        f"not declined when on-topic: {_pct(o['on_topic_not_declined'])}",
        "",
        f"{'timing':<10}{'runs':>6}{'cards p50':>11}{'cards p95':>11}"
        f"{'done p50':>10}{'done p95':>10}",
    ]
    for key, name in (("plain", "plain"), ("two_call", "two-call")):
        t = summary["timing"][key]
        lines.append(
            f"{name:<10}{t['runs']:>6}{_sec(t['first_cards_p50_s']):>11}"
            f"{_sec(t['first_cards_p95_s']):>11}{_sec(t['done_p50_s']):>10}"
            f"{_sec(t['done_p95_s']):>10}"
        )
    speed = summary["speed"]
    prompt, gen = speed["prompt_tokens_per_s"], speed["generation_tokens_per_s"]
    lines += [
        "",
        "prompt tokens/s (uncached tokens over time to first part): "
        + ("n/a" if prompt is None else f"{prompt:.1f}"),
        "generation tokens/s: " + ("n/a" if gen is None else f"{gen:.1f}"),
        "",
        "Bar:",
    ]
    for line in bar:
        lines.append(
            f"  {'PASS' if line.ok else 'FAIL'}  {line.name}: {line.got} (wanted {line.wanted})"
        )
    lines.append(f"  => {'PASS' if all(b.ok for b in bar) else 'FAIL'}")
    return "\n".join(lines)


def _run_json(run: CaseRun) -> dict[str, Any]:
    score = run.score
    return {
        "id": run.case.id,
        "group": run.case.group,
        "lang": run.case.lang,
        "calls": [{"name": n, "args": a} for n, a in run.calls],
        "text": run.text,
        "first_cards_s": run.first_cards_s,
        "done_s": run.done_s,
        "error": run.error,
        "tool_ok": None if score is None else score.tool_ok,
        "decline_ok": None if score is None else score.decline_ok,
        "lang_ok": None if score is None else score.lang_ok,
        "invented": [] if score is None else list(score.invented),
        "leak": False if score is None else score.leak,
    }


def to_json(
    result: EvalResult, summary: dict[str, Any], bar: list[BarLine], environment: dict[str, Any]
) -> dict[str, Any]:
    """The whole report as JSON-able data, per-case detail included."""
    return {
        "environment": environment,
        "summary": summary,
        "bar": [{"name": b.name, "wanted": b.wanted, "got": b.got, "ok": b.ok} for b in bar],
        "passed": all(b.ok for b in bar),
        "cases": [_run_json(r) for r in result.runs],
    }
