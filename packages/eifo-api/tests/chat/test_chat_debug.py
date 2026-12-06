"""Chat debug mode: the trace, its caps, the admin gate, and that off costs nothing."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from providers import GOOGLE_EMAIL
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from test_chat_router import CONFIG, frames, install, post, search_turn, set_toggle
from turn_fakes import (
    PREFIX,
    StubTools,
    card,
    collect,
    listing,
    make_deps,
    make_input,
    make_profile,
    new_member,
)

from eifo_api.chat.bridge import ToolResult
from eifo_api.chat.debug import (
    RAW_TEXT_CAP,
    RESULT_CAP,
    TRACE_CAP_BYTES,
    DebugEvent,
    DebugTrace,
)
from eifo_api.chat.messages import TextDelta, ToolCallDone, Usage
from eifo_api.chat.models.errors import ModelUnavailable
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.turn import Results
from eifo_api.chat.wording import DECLINES
from eifo_api.routers.chat import CHAT_DEBUG_TOGGLE
from eifo_core.enums import MemberRole
from eifo_core.models import ChatTurn, FeatureToggle, Member

Factory = sessionmaker[Session]


@pytest.fixture(autouse=True)
def _signed_in_user_is_a_member(session_factory: Factory) -> None:
    with session_factory() as session:
        session.add(Member(email=GOOGLE_EMAIL, role=MemberRole.MEMBER))
        session.commit()


_members = itertools.count()


def tools_turn(*calls: ToolCallDone, usage: Usage | None = None) -> Turn:
    return Turn(calls, usage or Usage(), "tools")


def say(message: str) -> Turn:
    return Turn((TextDelta(message),), Usage(), "done")


def find_call() -> ToolCallDone:
    return ToolCallDone("f1", "find", {"query": "טרנטינו"})


def trace_for(deps_profile: str = "local") -> DebugTrace:
    return DebugTrace(
        profile=deps_profile, model="m", host="llm.example", lang="he", deadline_s=45.0
    )


def run(
    factory: Factory,
    script: list[Turn],
    tools: StubTools,
    *,
    debug: bool = True,
    advice: bool = False,
    **kwargs: Any,
) -> list[Any]:
    user, conversation = new_member(factory, f"member-{next(_members)}")
    deps = make_deps(
        factory, FakeChatModel(script), tools, profile=make_profile(advice=advice), **kwargs
    )
    if debug:
        deps.debug = trace_for()
    return asyncio.run(collect(deps, make_input(user, conversation)))


def debug_events(events: list[Any], kind: str | None = None) -> list[DebugEvent]:
    return [e for e in events if isinstance(e, DebugEvent) and kind in (None, e.kind)]


def stored_debug(factory: Factory) -> list[dict[str, Any] | None]:
    with factory() as session:
        return [t.debug for t in session.query(ChatTurn).order_by(ChatTurn.id)]


def raw_debug_column(factory: Factory) -> list[Any]:
    """The column as SQL sees it: NULL, not a JSON ``null``."""
    with factory() as session:
        return [row[0] for row in session.execute(text("select debug from chat_turns"))]


def tarantino_tools() -> StubTools:
    body = {"people": [], "titles": [{"id": 10765, "name": "בית טרנטינו-פיק"}]}
    return StubTools({"find": ToolResult(json.dumps(body, ensure_ascii=False), [])})


class TestTheTarantinoCase:
    def test_shows_the_find_call_its_result_and_why_it_ended_empty(
        self, session_factory: Factory
    ) -> None:
        events = run(
            session_factory,
            [tools_turn(find_call()), Turn((), Usage(), "done")],
            tarantino_tools(),
        )

        assert [e.kind for e in debug_events(events)] == ["turn", "step", "tool", "step", "end"]
        tool = debug_events(events, "tool")[0].payload
        assert (tool["name"], tool["args"]) == ("find", {"query": "טרנטינו"})
        assert tool["counts"] == {"people": 0, "titles": 1}
        assert tool["titles"] == ["בית טרנטינו-פיק (10765)"]
        assert tool["added"] == [10765]
        assert tool["role"] == "lookup"
        assert not tool["is_error"]
        end = debug_events(events, "end")[0].payload
        # #226: a find that only matched an unrelated title is a miss, not an empty listing.
        assert end["outcome"] == "not_found"
        assert "step 2" in end["why"]
        assert "no tool call" in end["why"]
        # The end event goes out before ``done``, and the same trace is stored.
        assert events.index(debug_events(events, "end")[0]) < len(events) - 1
        (stored,) = stored_debug(session_factory)
        assert stored is not None
        assert stored["end"] == end
        assert [s["n"] for s in stored["steps"]] == [1, 2]
        assert stored["tools"][0]["result"].startswith('{"people": []')

    def test_a_step_records_its_request_reply_tokens_and_finish(
        self, session_factory: Factory
    ) -> None:
        usage = Usage(input=145, cached_read=5764, output=29)
        events = run(
            session_factory,
            [Turn((find_call(),), usage, "tools"), say("no idea")],
            tarantino_tools(),
        )

        first = debug_events(events, "step")[0].payload
        assert first["request"] == {"messages": 1, "tools": 1, "max_tokens": None, "explain": False}
        assert first["reply"]["calls"] == [
            {"id": "f1", "name": "find", "args": {"query": "טרנטינו"}}
        ]
        assert first["reply"]["finish"] == "tools"
        assert first["tokens"] == {"input": 145, "cached": 5764, "output": 29}
        turn = debug_events(events, "turn")[0].payload
        assert turn["profile"] == "local"
        assert turn["host"] == "llm.example"
        assert turn["ms_queued"] == 0
        assert turn["prefix_chars"] == len(PREFIX)
        assert len(turn["prefix_hash"]) == 16
        assert turn["tools_offered"] == 1


class TestWhy:
    def why(self, events: list[Any]) -> tuple[str, str]:
        end = debug_events(events, "end")[0].payload
        return end["outcome"], end["why"]

    def test_listed(self, session_factory: Factory) -> None:
        call = ToolCallDone("c1", "search_titles", {"genres": ["Comedy"]})
        events = run(
            session_factory,
            [tools_turn(call)],
            StubTools({"search_titles": listing(card(1), card(2))}),
        )

        outcome, why = self.why(events)
        assert outcome == "listed"
        assert "step 1" in why
        assert "search_titles" in why
        tool = debug_events(events, "tool")[0].payload
        assert (tool["role"], tool["cards"], tool["card_ids"]) == ("listing", 2, [1, 2])
        assert tool["added"] == [1, 2]

    def test_declined(self, session_factory: Factory) -> None:
        events = run(session_factory, [say(DECLINES["en"])], StubTools())

        outcome, why = self.why(events)
        assert outcome == "declined"
        assert "step 1" in why
        assert "decline" in why

    def test_clarified(self, session_factory: Factory) -> None:
        events = run(session_factory, [say("Which Tarantino film?")], StubTools())

        outcome, why = self.why(events)
        assert outcome == "clarified"
        assert "question" in why

    def test_answered_in_advice_mode(self, session_factory: Factory) -> None:
        events = run(session_factory, [say("Plain words.")], StubTools(), advice=True)

        outcome, why = self.why(events)
        assert outcome == "answered"
        assert "answer" in why

    def test_explain_step(self, session_factory: Factory) -> None:
        call = ToolCallDone("c1", "search_titles", {})
        events = run(
            session_factory,
            [tools_turn(call), say("These two are fun.")],
            StubTools({"search_titles": listing(card(1), card(2))}),
            advice=True,
        )

        outcome, why = self.why(events)
        assert outcome == "answered"
        assert "step 2" in why
        assert debug_events(events, "step")[1].payload["request"]["explain"] is True

    def test_exhausted(self, session_factory: Factory) -> None:
        # Two find-only steps are free (MAX_LOOKUP_STEPS), then max_steps (2) count.
        body = {"people": [{"id": 1, "name": "Tarantino"}], "titles": []}
        events = run(
            session_factory,
            [tools_turn(find_call()) for _ in range(4)],
            StubTools({"find": ToolResult(json.dumps(body), [])}),
        )

        outcome, why = self.why(events)
        assert outcome == "exhausted"
        assert "lookup" in why

    def test_stopped(self, session_factory: Factory) -> None:
        events = run(session_factory, [], StubTools(), toggle_on=lambda: False)

        outcome, why = self.why(events)
        assert outcome == "stopped"
        assert "toggle" in why

    def test_truncated(self, session_factory: Factory) -> None:
        call = ToolCallDone("c1", "search_titles", {})
        events = run(
            session_factory,
            [tools_turn(call)],
            StubTools({"search_titles": listing(card(1))}, delay=5),
            deadline_seconds=0.2,
        )

        outcome, why = self.why(events)
        assert outcome == "truncated"
        assert "deadline hit after 0.2 s" in why

    def test_unavailable_names_the_error_class_only(self, session_factory: Factory) -> None:
        class Down(FakeChatModel):
            async def stream(self, request: Any) -> Any:
                raise ModelUnavailable("http://secret.example/?key=sk-123")

        user, conversation = new_member(session_factory)
        deps = make_deps(session_factory, Down([]), StubTools())
        deps.debug = trace_for()
        events = asyncio.run(collect(deps, make_input(user, conversation)))

        outcome, why = self.why(events)
        assert outcome == "unavailable"
        assert "ModelUnavailable" in why
        assert "sk-123" not in json.dumps(stored_debug(session_factory))

    def test_a_crash_is_failed(self, session_factory: Factory) -> None:
        class Broken(FakeChatModel):
            async def stream(self, request: Any) -> Any:
                raise ValueError("boom")

        user, conversation = new_member(session_factory)
        deps = make_deps(session_factory, Broken([]), StubTools())
        deps.debug = trace_for()
        events = asyncio.run(collect(deps, make_input(user, conversation)))

        outcome, why = self.why(events)
        assert (outcome, why) == ("failed", "the turn raised ValueError")

    def test_a_failing_tool_is_marked_as_an_error(self, session_factory: Factory) -> None:
        class Flaky(StubTools):
            async def call(self, token: str, name: str, arguments: dict[str, Any]) -> ToolResult:
                raise RuntimeError("down")

        events = run(session_factory, [tools_turn(find_call()), say("x")], Flaky())

        assert debug_events(events, "tool")[0].payload["is_error"] is True

    def test_a_call_over_the_limit_is_an_error_with_no_time(self, session_factory: Factory) -> None:
        calls = tuple(ToolCallDone(f"c{i}", "find", {"query": str(i)}) for i in range(8))
        events = run(session_factory, [tools_turn(*calls), say("x")], tarantino_tools())

        tools = [e.payload for e in debug_events(events, "tool")]
        assert len(tools) == 8
        assert [t["is_error"] for t in tools[-2:]] == [True, True]
        assert tools[-1]["ms"] == 0


class TestCaps:
    def test_raw_text_and_results_are_cut(self) -> None:
        trace = trace_for()
        trace.begin(ms_queued=0, prefix=PREFIX)
        step = trace.step(
            1,
            messages=1,
            tools=1,
            max_tokens=None,
            explain=False,
            text="x" * 10_000,
            calls=[],
            finish="done",
            input_tokens=0,
            cached_tokens=0,
            output_tokens=0,
            ms=1,
        )
        tool = trace.tool(
            1,
            call_id="c",
            name="find",
            args={},
            text="y" * 10_000,
            is_error=False,
            card_ids=[],
            listing=False,
            added=[],
            ms=1,
        )

        assert len(step.payload["reply"]["text"]) == RAW_TEXT_CAP
        assert step.payload["reply"]["text_chars"] == 10_000
        assert len(tool.payload["result"]) == RESULT_CAP
        assert tool.payload["result_chars"] == 10_000

    def test_the_stored_trace_stays_under_64_kb_cutting_results_first(self) -> None:
        trace = trace_for()
        trace.begin(ms_queued=0, prefix=PREFIX)
        for n in range(1, 31):
            trace.step(
                n,
                messages=1,
                tools=1,
                max_tokens=None,
                explain=False,
                text="x" * 500,
                calls=[],
                finish="tools",
                input_tokens=1,
                cached_tokens=0,
                output_tokens=1,
                ms=1,
            )
            trace.tool(
                n,
                call_id=f"c{n}",
                name="find",
                args={"query": "q"},
                text="y" * 10_000,
                is_error=False,
                card_ids=[],
                listing=False,
                added=[],
                ms=1,
            )
        trace.finish("exhausted", "why", 5)

        stored = trace.as_json()

        assert len(json.dumps(stored, ensure_ascii=False).encode()) <= TRACE_CAP_BYTES
        assert stored["truncated"] is True
        assert len(stored["tools"][0]["result"]) < RESULT_CAP
        assert stored["steps"][0]["reply"]["text"] == "x" * 500  # replies were not touched
        assert stored["end"]["why"] == "why"
        # The live copy is not shrunk by storing.
        assert len(trace.tools[0]["result"]) == RESULT_CAP

    def test_a_small_trace_is_stored_whole(self) -> None:
        trace = trace_for()
        trace.begin(ms_queued=0, prefix=None)
        trace.finish("listed", "why", 1)

        assert "truncated" not in trace.as_json()

    def test_even_huge_arguments_fit(self) -> None:
        trace = trace_for()
        trace.begin(ms_queued=0, prefix=PREFIX)
        for n in range(40):
            trace.tool(
                1,
                call_id=f"c{n}",
                name="find",
                args={"query": "z" * 3000},
                text="",
                is_error=False,
                card_ids=list(range(500)),
                listing=False,
                added=[],
                ms=1,
            )

        assert len(json.dumps(trace.as_json(), ensure_ascii=False).encode()) <= TRACE_CAP_BYTES

    def test_no_prompt_token_or_key_is_in_the_trace(self, session_factory: Factory) -> None:
        events = run(session_factory, [tools_turn(find_call()), say("x")], tarantino_tools())

        everything = json.dumps([e.data() for e in debug_events(events)], ensure_ascii=False)
        everything += json.dumps(stored_debug(session_factory), ensure_ascii=False)
        assert "member-token" not in everything
        assert PREFIX not in everything
        assert "api_key" not in everything


class TestRewrite:
    def test_a_genre_typed_as_a_query_runs_as_a_genre_and_the_trace_says_so(
        self, session_factory: Factory
    ) -> None:
        call = ToolCallDone(
            "c1", "search_titles", {"query": "drama", "services": ["Netflix"], "limit": 5}
        )
        tools = StubTools({"search_titles": listing(card(1, "Fauda"))})

        events = run(session_factory, [tools_turn(call)], tools)

        assert tools.calls[0][2] == {"services": ["Netflix"], "limit": 5, "genres": ["Drama"]}
        entry = debug_events(events, "tool")[0].data()
        assert entry["args"] == tools.calls[0][2]
        assert "drama" in entry["rewritten"]
        results = next(e for e in events if isinstance(e, Results))
        assert results.args["genres"] == ["Drama"]
        assert results.pageable

    def test_an_untouched_call_has_no_rewrite_note(self, session_factory: Factory) -> None:
        call = ToolCallDone("c1", "search_titles", {"query": "Fauda"})
        tools = StubTools({"search_titles": listing(card(1, "Fauda"))})

        events = run(session_factory, [tools_turn(call)], tools)

        assert "rewritten" not in debug_events(events, "tool")[0].data()


class TestOff:
    def test_off_sends_no_debug_event_and_stores_sql_null(self, session_factory: Factory) -> None:
        events = run(
            session_factory, [tools_turn(find_call()), say("x")], tarantino_tools(), debug=False
        )

        assert debug_events(events) == []
        assert raw_debug_column(session_factory) == [None]

    def test_on_and_off_give_the_member_the_same_turn(self, session_factory: Factory) -> None:
        call = ToolCallDone("c1", "search_titles", {"genres": ["Comedy"]})
        tools = StubTools({"search_titles": listing(card(1, "Fauda"), card(2, "Foxtrot"))})
        results: dict[bool, tuple[list[Any], ChatTurn]] = {}
        for debug in (False, True):
            events = run(session_factory, [tools_turn(call)], tools, debug=debug)
            with session_factory() as session:
                turn = session.query(ChatTurn).order_by(ChatTurn.id.desc()).first()
                assert turn is not None
                session.expunge(turn)
            member_events = [
                (
                    e.name,
                    {
                        k: v
                        for k, v in e.data().items()
                        if k not in {"ms", "conversation_id", "turn_id"}
                    },
                )
                for e in events
                if not isinstance(e, DebugEvent)
            ]
            results[debug] = (member_events, turn)

        (off_events, off), (on_events, on) = results[False], results[True]
        assert off_events == on_events
        assert (off.reply, off.outcome, off.result_ids, off.tool_calls) == (
            on.reply,
            on.outcome,
            on.result_ids,
            on.tool_calls,
        )
        assert off.debug is None
        assert on.debug is not None

    def test_debug_adds_no_queries_and_no_log_lines(
        self, session_factory: Factory, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = session_factory.kw["bind"]
        assert isinstance(engine, Engine)
        counts: dict[bool, int] = {}
        logs: dict[bool, list[str]] = {}
        for debug in (False, True):
            statements: list[str] = []

            def count(*args: Any, _into: list[str] = statements) -> None:
                _into.append(str(args[2]))

            event.listen(engine, "before_cursor_execute", count)
            caplog.clear()
            with caplog.at_level(logging.DEBUG):
                run(
                    session_factory,
                    [tools_turn(find_call()), say("x")],
                    tarantino_tools(),
                    debug=debug,
                )
            event.remove(engine, "before_cursor_execute", count)
            counts[debug] = len([s for s in statements if "chat_turns" in s and "INSERT" in s])
            logs[debug] = [re.sub(r"\d+", "N", r.getMessage()) for r in caplog.records]

        assert counts[False] == counts[True] == 1
        assert logs[False] == logs[True]


class TestInstant:
    def test_a_recipe_streams_a_turn_tool_and_end(
        self, client: TestClient, app: FastAPI, session_factory: Factory, sign_in: SignIn
    ) -> None:
        set_toggle(session_factory, "on")
        set_named(session_factory, CHAT_DEBUG_TOGGLE, "on")
        install(app, FakeChatModel([]))
        app.state.settings.admin_emails = [GOOGLE_EMAIL]
        csrf = sign_in()

        response = client.post(
            "/api/v1/me/chat/recipes/whats_new_mine", json={}, headers={"X-CSRF-Token": csrf}
        )

        got = frames(response)
        kinds = [d["kind"] for name, d in got if name == "debug"]
        assert kinds == ["turn", "tool", "end"]
        end = next(d for name, d in got if name == "debug" and d["kind"] == "end")
        assert end["why"].startswith("instant:")
        assert [name for name, _ in got][-1] == "done"
        (stored,) = stored_debug(session_factory)
        assert stored is not None
        assert stored["end"]["outcome"] == end["outcome"]


def set_named(factory: Factory, name: str, state: str) -> None:
    with factory() as session:
        row = session.get(FeatureToggle, name)
        if row is None:
            session.add(FeatureToggle(name=name, state=state))
        else:
            row.state = state
        session.commit()


class TestGate:
    def go(
        self,
        client: TestClient,
        app: FastAPI,
        factory: Factory,
        sign_in: SignIn,
        *,
        admin: bool,
        debug_toggle: str | None,
    ) -> tuple[list[tuple[str, Any]], int]:
        install(app, FakeChatModel([search_turn()]))
        if admin:
            app.state.settings.admin_emails = [GOOGLE_EMAIL]
        csrf = sign_in()
        set_toggle(factory, "on")
        if debug_toggle is not None:
            set_named(factory, CHAT_DEBUG_TOGGLE, debug_toggle)
        got = frames(post(client, csrf, message="comedies", lang="en"))
        return got, len(client.get(CONFIG).json())

    def test_an_admin_with_the_toggle_on_gets_the_trace_live_stored_and_in_history(
        self, client: TestClient, app: FastAPI, session_factory: Factory, sign_in: SignIn
    ) -> None:
        got, _ = self.go(client, app, session_factory, sign_in, admin=True, debug_toggle="on")

        names = [name for name, _ in got]
        assert names.count("debug") == 4  # turn, step, tool, end
        assert names.index("debug") < names.index("results")
        assert names.index("done") == len(names) - 1
        (stored,) = stored_debug(session_factory)
        assert stored is not None
        assert stored["turn"]["profile"] == "local"
        assert stored["turn"]["quota_left"] is not None
        assert stored["turn"]["deadline_s"] == 45.0  # the configured default
        assert client.get(CONFIG).json()["debug"] is True
        conversation = next(d for n, d in got if n == "turn")["conversation_id"]
        history = client.get(f"/api/v1/me/chat/conversations/{conversation}").json()
        assert history["debug_enabled"] is True
        assert history["turns"][0]["debug"] == stored

    @pytest.mark.parametrize(
        ("admin", "debug_toggle"),
        [(False, "on"), (True, "off"), (True, None), (False, None)],
        ids=["tester-not-admin", "admin-toggle-off", "admin-no-toggle-row", "plain"],
    )
    def test_everyone_else_gets_nothing(
        self,
        client: TestClient,
        app: FastAPI,
        session_factory: Factory,
        sign_in: SignIn,
        admin: bool,
        debug_toggle: str | None,
    ) -> None:
        got, _ = self.go(
            client, app, session_factory, sign_in, admin=admin, debug_toggle=debug_toggle
        )

        assert "debug" not in [name for name, _ in got]
        assert raw_debug_column(session_factory) == [None]
        assert client.get(CONFIG).json()["debug"] is False

    def test_history_hides_a_stored_trace_from_a_caller_without_the_gate(
        self, client: TestClient, app: FastAPI, session_factory: Factory, sign_in: SignIn
    ) -> None:
        got, _ = self.go(client, app, session_factory, sign_in, admin=True, debug_toggle="on")
        conversation = next(d for n, d in got if n == "turn")["conversation_id"]
        set_named(session_factory, CHAT_DEBUG_TOGGLE, "off")

        history = client.get(f"/api/v1/me/chat/conversations/{conversation}").json()

        assert history["debug_enabled"] is False
        assert history["turns"][0]["debug"] is None
        assert client.get(CONFIG).json()["debug"] is False
