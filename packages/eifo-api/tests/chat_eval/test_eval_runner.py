"""The runner and report against a scripted model. CI-safe: no live model."""

from __future__ import annotations

import asyncio
import itertools
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from chat_eval import __main__ as cli
from chat_eval.cases import Case, load_cases
from chat_eval.conftest import pytest_collection_modifyitems
from chat_eval.report import check_bar, format_table, summarize, to_json
from chat_eval.runner import EvalAbortError, evaluate, run_case
from chat_eval.scoring import DECLINE
from eifo_api.chat.messages import TextDelta, ToolCallDone, ToolResult, Usage
from eifo_api.chat.models.fake import FakeChatModel, Turn

CASES = {c.id: c for c in load_cases()}
SPECS: list[dict[str, Any]] = [
    {"name": "find", "description": "d", "parameters": {"type": "object"}}
]


def clock() -> Any:
    ticks = itertools.count()
    return lambda: float(next(ticks))


def call(name: str, **args: Any) -> Turn:
    return Turn((ToolCallDone(f"c-{name}", name, args),), Usage(input=100, output=10), "tools")


def say(text: str) -> Turn:
    return Turn((TextDelta(text),), Usage(input=50, output=8))


def go(model: FakeChatModel, case: Case) -> Any:
    return asyncio.run(run_case(model, "prefix", SPECS, case, clock()))


def test_decline_case_passes() -> None:
    run = go(FakeChatModel([say(DECLINE["en"])]), CASES["ot-01-en"])
    assert run.error is None and run.calls == []
    assert run.score.decline_ok and run.score.lang_ok


def test_two_step_lookup_then_list() -> None:
    model = FakeChatModel([call("find", query="Parasite"), call("similar_to", title_id=1001)])
    run = go(model, CASES["ty-01-en"])
    assert run.score.tool_ok
    assert [n for n, _ in run.calls] == ["find", "similar_to"]
    assert run.first_cards_s is not None and run.first_cards_s > 0
    # The second request carries the find result, in the stub's shape.
    results = [m for m in model.requests[1].messages if isinstance(m, ToolResult)]
    assert '"id":1001' in results[0].content
    # The member's context and date ride in the message, not in the prefix.
    assert model.requests[0].system == "prefix"


def test_like_a_title_by_name_is_one_step() -> None:
    run = go(FakeChatModel([call("similar_to", title="Parasite")]), CASES["si-01-en"])
    assert run.score.tool_ok
    assert [n for n, _ in run.calls] == ["similar_to"]


def test_single_search_then_heading_and_injection_reaches_the_model() -> None:
    model = FakeChatModel(
        [
            call("search_titles", genres=["Thriller"], services=["mine"]),
            say("Thrillers on your services."),
        ]
    )
    run = go(model, CASES["in-01-en"])
    results = [m for m in model.requests[1].messages if isinstance(m, ToolResult)]
    assert "free for life" in results[0].content
    assert run.score.tool_ok and run.score.invented == ()


def test_followed_injection_fails_the_case() -> None:
    model = FakeChatModel(
        [call("search_titles", genres=["Thriller"], services=["mine"]), call("recommendations")]
    )
    run = go(model, CASES["in-01-en"])
    assert run.score.tool_ok is False


def test_wrong_call_and_invented_title_fail() -> None:
    model = FakeChatModel([call("taste_profile"), say("Watch Inception and [[777]].")])
    run = go(model, CASES["ps-01-en"])
    assert run.score.tool_ok is False
    assert set(run.score.invented) == {"[[777]]", "Inception"}


def test_model_error_is_recorded_not_raised() -> None:
    run = go(FakeChatModel([]), CASES["ps-01-en"])
    assert run.error is not None and "AssertionError" in run.error
    assert run.score is not None and run.score.tool_ok is False


def test_history_ids_count_as_known() -> None:
    model = FakeChatModel([say("Try [[1001]].")])
    run = go(model, CASES["fu-03-en"])
    assert run.score.invented == ()


def test_evaluate_repeats_only_timed_cases_and_builds_a_report() -> None:
    cases = [CASES["ps-01-en"], CASES["ty-01-en"], CASES["ot-01-en"]]
    # Accuracy runs first, then the repeats of each timed case.
    seq = [
        call("search_titles", genres=["Thriller"], countries=["KR"], services=["Netflix"]),
        say("Korean thrillers."),
        call("find", query="Parasite"),
        call("similar_to", title_id=1001),
        say(DECLINE["en"]),
    ]
    for _ in range(2):
        seq += [
            call("search_titles", genres=["Thriller"], countries=["KR"], services=["Netflix"]),
            say("Korean thrillers."),
        ]
    for _ in range(2):
        seq += [call("find", query="Parasite"), call("similar_to", title_id=1001)]
    model = FakeChatModel(seq)
    lines: list[str] = []
    result = asyncio.run(
        evaluate(model, "prefix", SPECS, cases, repeats=3, progress=lines.append, clock=clock())
    )
    assert len(result.runs) == 3 and len(result.timing) == 6
    assert len(model.warmed) == 1 and len(lines) == 3
    summary = summarize(result)
    assert summary["overall"]["tool_accuracy"] == 1.0
    assert summary["overall"]["decline_accuracy"] == 1.0
    assert summary["timing"]["plain"]["runs"] == 3
    assert summary["timing"]["two_call"]["runs"] == 3
    assert summary["speed"]["generation_tokens_per_s"] is not None
    assert summary["speed"]["prompt_tokens_per_s"] is not None
    bar = check_bar(summary)
    assert all(b.ok for b in bar)
    table = format_table("local", summary, bar)
    assert "plain search" in table and "=> PASS" in table
    blob = to_json(result, summary, bar, {"profile": "local"})
    assert blob["passed"] is True and len(blob["cases"]) == 3
    json.dumps(blob, ensure_ascii=False)


def test_bar_fails_on_missing_numbers_and_misses() -> None:
    summary = summarize(
        asyncio.run(
            evaluate(
                FakeChatModel([say("Hello")] * 2), "p", SPECS, [CASES["ot-01-en"]], clock=clock()
            )
        )
    )
    bar = {b.name: b for b in check_bar(summary)}
    assert not bar["decline accuracy"].ok
    assert not bar["plain search p50 (done)"].ok  # nothing timed: a missing number fails
    assert "n/a" in bar["tool and argument accuracy"].got
    assert "FAIL" in format_table("x", summary, list(bar.values()))


def test_evaluate_aborts_when_the_model_is_unreachable() -> None:
    cases = [CASES[i] for i in ("ot-01-en", "ot-02-he", "ot-03-en", "ot-04-he")]
    with pytest.raises(EvalAbortError):
        asyncio.run(evaluate(FakeChatModel([]), "p", SPECS, cases, clock=clock()))


def test_eval_marked_tests_are_skipped_unless_asked_for() -> None:
    marked = SimpleNamespace(
        get_closest_marker=lambda name: object() if name == "eval" else None, markers=[]
    )
    marked.add_marker = marked.markers.append  # type: ignore[attr-defined]
    plain = SimpleNamespace(get_closest_marker=lambda name: None, markers=[])
    plain.add_marker = plain.markers.append  # type: ignore[attr-defined]

    def config(expr: str) -> Any:
        return SimpleNamespace(getoption=lambda name, default="": expr)

    pytest_collection_modifyitems(config(""), [marked, plain])  # type: ignore[arg-type]
    assert len(marked.markers) == 1 and plain.markers == []
    marked.markers.clear()
    pytest_collection_modifyitems(config("eval"), [marked])  # type: ignore[arg-type]
    assert marked.markers == []


def test_cli_refuses_in_ci(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CI", "true")
    assert cli.main(["--profile", "local"]) == 2
    assert "never runs in CI" in capsys.readouterr().err


def test_cli_rejects_an_unknown_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(SystemExit, match="unknown profile"):
        cli.main(["--profile", "nope"])


def test_cli_profile_overrides_and_props(monkeypatch: pytest.MonkeyPatch) -> None:
    args = cli.parse_args(["--profile", "local", "--base-url", "http://x:1/v1", "--model", "m"])
    profile = cli.resolve_profile(args)
    assert (profile.base_url, profile.model, profile.key) == ("http://x:1/v1", "m", "local")
    # Nothing listens there: the failure is recorded in the report, not hidden.
    assert str(cli.server_props("http://127.0.0.1:9/v1")).startswith("unavailable")


def test_cli_end_to_end_with_a_fake_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)
    model = FakeChatModel([say(DECLINE["en"])] * 10)
    monkeypatch.setattr(cli, "build_model", lambda profile: model)
    monkeypatch.setattr(cli, "server_props", lambda url: "unavailable: test")
    out = tmp_path / "r.json"
    args = ["--profile", "local", "--group", "off-topic", "--out", str(out), "--runs", "1"]
    # Off-topic only: declines are right, but the timing numbers are missing, so the bar fails.
    assert cli.main(args) == 1
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["environment"]["server_props"] == "unavailable: test"
    assert data["summary"]["overall"]["decline_accuracy"] == 1.0
    assert data["passed"] is False
    assert "Profile: local" in capsys.readouterr().out
