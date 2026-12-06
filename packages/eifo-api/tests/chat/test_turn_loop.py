"""The turn loop with a FakeChatModel: slow mode, advice mode, ceilings, ends, records."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from seed import Seeded
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from turn_fakes import (
    PREFIX,
    HangingModel,
    StubTools,
    card,
    collect,
    listing,
    lookup,
    make_deps,
    make_input,
    make_profile,
    new_member,
)

from eifo_api.chat import store
from eifo_api.chat.bridge import ToolResult
from eifo_api.chat.messages import (
    AssistantText,
    TextDelta,
    ToolCall,
    ToolCallDone,
    Usage,
    UserText,
)
from eifo_api.chat.messages import ToolResult as ToolResultMessage
from eifo_api.chat.models.errors import ModelTimeout, ModelUnavailable
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.turn import (
    MAX_TOOL_CALLS,
    Done,
    Failed,
    Results,
    Status,
    Text,
    TurnStarted,
    run_turn,
)
from eifo_api.chat.wording import DECLINES, NOTICES, not_found_notice
from eifo_api.metrics import chat as chat_metrics
from eifo_core.models import ChatConversation, ChatTurn, ChatUsageDay
from eifo_core.settings import ChatPrice

Factory = sessionmaker[Session]


def call(call_id: str, name: str, **args: Any) -> ToolCallDone:
    return ToolCallDone(call_id, name, args)


def tools_turn(*calls: ToolCallDone, text: str = "", usage: Usage | None = None) -> Turn:
    parts: tuple[Any, ...] = (TextDelta(text), *calls) if text else calls
    return Turn(parts, usage or Usage(), "tools")


def kinds(events: list[Any]) -> list[str]:
    return [type(event).__name__ for event in events]


def texts(events: list[Any]) -> list[Text]:
    return [e for e in events if isinstance(e, Text)]


def done(events: list[Any]) -> Done:
    last = events[-1]
    assert isinstance(last, Done)
    return last


def stored(factory: Factory) -> list[ChatTurn]:
    with factory() as session:
        return list(session.scalars(select(ChatTurn).order_by(ChatTurn.id)))


COMEDY = {"genres": ["Comedy"], "services": ["mine"], "max_minutes": 120}


class TestSlowMode:
    def test_ends_as_soon_as_a_listing_tool_returns(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(
                    call("c1", "search_titles", **COMEDY), text="Here are some great comedies!"
                )
            ]
        )
        tools = StubTools({"search_titles": listing(card(1, "Fauda"), card(2, "Shtisel"))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert kinds(events) == ["TurnStarted", "Status", "Results", "Text", "Text", "Done"]
        assert len(model.requests) == 1
        assert [c[1] for c in tools.calls] == ["search_titles"]
        # The model's words are dropped; the server writes the heading.
        assert [t.text for t in texts(events)] == [
            "Comedies on your services, under two hours",
            "The best-scored comedy on your services this month.",
        ]
        assert "great comedies" not in " ".join(t.text for t in texts(events))
        assert done(events).outcome == "listed"

    def test_status_names_the_tool_with_pills_from_the_arguments(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "search_titles", **COMEDY))])
        tools = StubTools({"search_titles": listing(card(1))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        status = next(e for e in events if isinstance(e, Status))
        assert (status.tool, status.call_id) == ("search_titles", "c1")
        assert status.label == "Searching the catalog"
        assert [p["kind"] for p in status.pills] == ["services", "genre", "runtime"]

    def test_results_carry_up_to_twelve_cards_total_href_and_chips(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "search_titles", **COMEDY))])
        cards = [card(i, f"T{i}") for i in range(1, 16)]
        tools = StubTools({"search_titles": listing(*cards, total=240)})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        results = next(e for e in events if isinstance(e, Results))
        assert [c["id"] for c in results.cards] == list(range(1, 13))
        assert results.total == 240
        assert results.catalog_href is not None
        assert results.catalog_href.startswith("/#/?")
        assert "runtime_max=120" in results.catalog_href
        assert any(chip["label"] == "Shorter" for chip in results.refine)

    def test_a_clarifying_question_is_kept(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([Turn((TextDelta("Which service do you have?"),))])
        tools = StubTools()

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert [(t.kind, t.text) for t in texts(events)] == [
            ("question", "Which service do you have?")
        ]
        assert done(events).outcome == "clarified"

    def test_the_decline_sentence_is_kept_and_counted(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([Turn((TextDelta(f'"{DECLINES["en"]}"'),))])

        events = asyncio.run(
            collect(make_deps(session_factory, model, StubTools()), make_input(user, conversation))
        )

        assert [(t.kind, t.text) for t in texts(events)] == [("decline", DECLINES["en"])]
        assert done(events).outcome == "declined"
        with session_factory() as session:
            usage = store.usage_for_day(session, user)
            assert usage is not None
            assert (usage.turns, usage.declines) == (1, 1)

    def test_other_model_text_is_dropped_and_declined(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([Turn((TextDelta("Sure! Fauda is great, watch it."),))])

        events = asyncio.run(
            collect(make_deps(session_factory, model, StubTools()), make_input(user, conversation))
        )

        assert done(events).outcome == "declined"
        assert [(t.kind, t.text) for t in texts(events)] == [("decline", DECLINES["en"])]

    def run_plain(
        self,
        factory: Factory,
        text: str,
        *,
        message: str = "write me a cover letter",
        lang: str = "en",
        advice: bool = False,
        member: tuple[int, int] | None = None,
    ) -> tuple[list[Any], int]:
        user, conversation = member or new_member(factory)
        model = FakeChatModel([Turn((TextDelta(text),))])
        deps = make_deps(factory, model, StubTools(), profile=make_profile(advice=advice))
        events = asyncio.run(collect(deps, make_input(user, conversation, message, lang)))
        with factory() as session:
            usage = store.usage_for_day(session, user)
            assert usage is not None
            return events, usage.turns + usage.declines

    @pytest.mark.parametrize(
        ("text", "lang", "reason"),
        [
            (DECLINES["en"], "en", "exact"),
            (f'"{DECLINES["en"]}"', "en", "exact"),
            (DECLINES["en"].rstrip("."), "en", "near"),
            (f"Sorry. {DECLINES['en']} Anything else?", "en", "near"),
            (f"“{DECLINES['he']}”", "he", "exact"),
            (f"סליחה, {DECLINES['he'].rstrip('.')}", "he", "near"),
            ("Sorry, I can't write cover letters, I only help with movies.", "en", "no_tool"),
            ("Dear hiring manager, I am writing to apply for the post of", "en", "no_tool"),
            ("מצטער, אני לא כותב מכתבים.", "he", "no_tool"),
            ("", "en", "no_tool"),
        ],
    )
    def test_an_off_topic_turn_is_declined_by_its_outcome(
        self, session_factory: Factory, text: str, lang: str, reason: str
    ) -> None:
        series = chat_metrics.TURNS.labels("declined", reason)
        before = float(series._value.get())
        events, units = self.run_plain(session_factory, text, lang=lang)

        assert float(series._value.get()) == before + 1
        assert done(events).outcome == "declined"
        assert [(t.kind, t.text) for t in texts(events)] == [("decline", DECLINES[lang])]  # type: ignore[index]
        assert units == 2
        assert "letter" not in " ".join(t.text for t in texts(events))
        with session_factory() as session:
            turn = session.scalars(select(ChatTurn)).one()
            assert turn.outcome == "declined"
            assert turn.reply == DECLINES[lang]  # type: ignore[index]

    def test_the_decline_reason_reaches_the_metric(self, session_factory: Factory) -> None:
        def count(reason: str) -> float:
            return float(chat_metrics.TURNS.labels("declined", reason)._value.get())

        before = {r: count(r) for r in chat_metrics.DECLINE_REASONS}
        member = new_member(session_factory)
        self.run_plain(session_factory, DECLINES["en"], member=member)
        self.run_plain(session_factory, "Sorry, no letters.", member=member)
        self.run_plain(session_factory, DECLINES["en"].rstrip("."), member=member)
        after = {r: count(r) for r in chat_metrics.DECLINE_REASONS}
        assert {r: after[r] - before[r] for r in after} == {"exact": 1, "near": 1, "no_tool": 1}

    @pytest.mark.parametrize(
        ("message", "text", "lang"),
        [
            ("hi", "Hello!", "en"),
            ("hi", "I can only help you find something to watch.", "en"),
            ("שלום", "", "he"),
            ("hi", DECLINES["en"], "en"),
            ("שלום", DECLINES["he"], "he"),
            ("comedies", "Hey there", "en"),
        ],
    )
    def test_a_greeting_is_not_punished(
        self, session_factory: Factory, message: str, text: str, lang: str
    ) -> None:
        events, units = self.run_plain(session_factory, text, message=message, lang=lang)

        assert done(events).outcome == "clarified"
        assert [(t.kind, t.text) for t in texts(events)] == [
            ("question", NOTICES[lang]["greeting"])  # type: ignore[index]
        ]
        assert units == 1

    def test_a_short_question_is_clarified_for_one_unit(self, session_factory: Factory) -> None:
        events, units = self.run_plain(session_factory, "Which service do you have?")
        assert done(events).outcome == "clarified"
        assert units == 1

    def test_advice_mode_keeps_its_answer(self, session_factory: Factory) -> None:
        events, units = self.run_plain(
            session_factory, "I can compare two titles if you name them.", advice=True
        )
        assert done(events).outcome == "answered"
        assert units == 1

    def test_a_lookup_that_finds_nothing_is_not_found_not_declined(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "find", query="Nobody")),
                Turn((TextDelta("Sorry, nothing found."),)),
            ]
        )
        events = asyncio.run(
            collect(make_deps(session_factory, model, StubTools()), make_input(user, conversation))
        )

        # #226: a name that found nothing is "not_found", still not a decline.
        assert done(events).outcome == "not_found"
        assert [t.kind for t in texts(events)] == ["notice"]
        with session_factory() as session:
            usage = store.usage_for_day(session, user)
            assert usage is not None
            assert (usage.turns, usage.declines) == (1, 0)
            conv = session.get(ChatConversation, conversation)
            assert conv is not None
            assert not store.lock_on_decline_streak(session, conv, 3)

    def test_three_reworded_refusals_lock_the_conversation(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        for _ in range(3):
            model = FakeChatModel([Turn((TextDelta("Sorry, I only do movies."),))])
            asyncio.run(
                collect(
                    make_deps(session_factory, model, StubTools()),
                    make_input(user, conversation, "cover letter"),
                )
            )
        with session_factory() as session:
            conv = session.get(ChatConversation, conversation)
            assert conv is not None
            assert conv.locked

    def test_two_lookups_and_a_search_fit_in_two_steps(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "find", query="טרנטינו")),
                tools_turn(call("c2", "find", query="Tarantino")),
                tools_turn(call("c3", "search_titles", person_id=59053)),
            ]
        )
        tools = StubTools({"find": lookup((1, "A")), "search_titles": listing(card(1))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert len(model.requests) == 3
        assert done(events).outcome == "listed"

    def test_a_find_with_no_person_or_title_says_the_name_was_not_found(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "find", query="טרנטינו")),
                Turn((TextDelta("Hmm."),)),
            ]
        )
        tools = StubTools({"find": ToolResult('{"titles": [], "people": []}', [])})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert done(events).outcome == "not_found"
        assert [t.text for t in texts(events)] == [not_found_notice("en", "טרנטינו")]
        assert "טרנטינו" in texts(events)[0].text

    def test_a_find_that_returned_the_title_is_not_a_miss(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [tools_turn(call("c1", "find", query="fauda")), Turn((TextDelta("Hmm."),))]
        )
        tools = StubTools({"find": lookup((7, "Fauda"))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert done(events).outcome == "empty"

    def test_an_unrelated_title_containing_the_query_is_still_a_miss(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [tools_turn(call("c1", "find", query="טרנטינו")), Turn((TextDelta("Hmm."),))]
        )
        tools = StubTools({"find": lookup((9, "בית טרנטינו-פיק"))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert done(events).outcome == "not_found"

    def test_a_lookup_then_a_listing_takes_two_model_calls(
        self, session_factory: Factory, catalog: Seeded
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "find", query="Fauda")),
                tools_turn(call("c2", "similar_to", title_id=catalog.fauda)),
            ]
        )
        tools = StubTools(
            {
                "find": lookup((catalog.fauda, "Fauda")),
                "similar_to": listing(card(catalog.foxtrot, "Foxtrot")),
            }
        )

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert len(model.requests) == 2
        # The second call sees the lookup's answer.
        second = model.requests[1].messages
        assert any(isinstance(m, ToolCall) and m.name == "find" for m in second)
        assert any(isinstance(m, ToolResultMessage) and "Fauda" in m.content for m in second)
        assert [t.kind for t in texts(events)] == ["heading", "why"]
        assert [t.text for t in texts(events)] == [
            "Titles like Fauda",
            "Because you asked for titles like Fauda.",
        ]
        assert done(events).outcome == "listed"

    def test_like_a_title_by_name_is_one_model_step(
        self, session_factory: Factory, catalog: Seeded
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "similar_to", title="Fauda"))])
        body = {
            "total": 1,
            "results": [],
            "resolved": {"title": "Fauda", "id": catalog.fauda, "year": 2015},
            "also": [{"id": 99, "name": "Fauda II", "year": 2017}],
        }
        tools = StubTools(
            {"similar_to": ToolResult(json.dumps(body), [card(catalog.foxtrot, "Foxtrot")])}
        )

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert len(model.requests) == 1
        assert done(events).outcome == "listed"
        # The tool got the name; everything shown uses the id it resolved to.
        assert tools.calls[0][2] == {"title": "Fauda"}
        (results,) = [e for e in events if isinstance(e, Results)]
        assert results.args == {"title_id": catalog.fauda}
        assert all(
            "title" not in chip["args"] and chip["args"]["title_id"] == catalog.fauda
            for chip in results.refine
        )
        assert texts(events)[0].text == "Titles like Fauda"

    def test_a_persons_films_by_name_are_one_model_step(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [tools_turn(call("c1", "search_titles", person="טרנטינו", person_role="director"))]
        )
        body = {"total": 1, "results": [], "resolved": {"person": "Quentin Tarantino", "id": 77}}
        tools = StubTools(
            {"search_titles": ToolResult(json.dumps(body), [card(5, "Pulp Fiction", 1994)])}
        )

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert len(model.requests) == 1
        assert done(events).outcome == "listed"
        (results,) = [e for e in events if isinstance(e, Results)]
        assert results.args == {"person_role": "director", "person_id": 77}
        assert results.catalog_href is not None
        assert all("person" not in chip["args"] for chip in results.refine)

    def test_an_unknown_name_is_not_found(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [tools_turn(call("c1", "similar_to", title="Zzzz")), Turn((TextDelta("Hmm."),))]
        )
        body = {"total": 0, "results": [], "not_found": "Zzzz"}
        tools = StubTools({"similar_to": ToolResult(json.dumps(body), [])})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert not [e for e in events if isinstance(e, Results)]
        assert done(events).outcome == "not_found"

    def test_steps_stop_at_the_profiles_max_steps(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "find", query="a")),
                tools_turn(call("c2", "find", query="a")),
                tools_turn(call("c3", "find", query="a")),
                tools_turn(call("c4", "find", query="a")),
                tools_turn(call("c5", "search_titles")),  # never reached
            ]
        )
        tools = StubTools({"find": lookup((1, "A"))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        # Two lookups are free, then two counted steps (the profile's max_steps).
        assert len(model.requests) == 4
        assert done(events).outcome == "exhausted"
        assert not any(isinstance(e, Results) for e in events)

    def test_a_failed_listing_lets_the_model_try_again(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "search_titles", genres=["Nope"])),
                tools_turn(call("c2", "search_titles", genres=["Comedy"])),
            ]
        )
        tools = StubTools()
        tools.answers["search_titles"] = ToolResult("Unknown genre", [], is_error=True)

        async def go() -> list[Any]:
            original = tools.call

            async def flaky(token: str, name: str, arguments: dict[str, Any]) -> ToolResult:
                if len(tools.calls) == 1:
                    tools.answers["search_titles"] = listing(card(1))
                return await original(token, name, arguments)

            tools.call = flaky  # type: ignore[method-assign]
            return await collect(
                make_deps(session_factory, model, tools), make_input(user, conversation)
            )

        events = asyncio.run(go())

        assert len(model.requests) == 2
        assert sum(isinstance(e, Results) for e in events) == 1
        err = next(
            m for m in model.requests[1].messages if isinstance(m, ToolResultMessage) and m.is_error
        )
        assert "Unknown genre" in err.content


class TestCeilings:
    def test_at_most_six_tool_calls_a_turn(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(*(call(f"a{i}", "find", query=str(i)) for i in range(4))),
                tools_turn(*(call(f"b{i}", "find", query=str(i)) for i in range(4))),
                tools_turn(call("z", "search_titles")),
            ]
        )
        tools = StubTools({"find": lookup((1, "A"))})
        profile = make_profile(max_steps=3)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation),
            )
        )

        assert len(tools.calls) == MAX_TOOL_CALLS == 6
        # The two over the line were answered with an error, not run.
        third = model.requests[2].messages
        refused = [m for m in third if isinstance(m, ToolResultMessage) and m.is_error]
        assert len(refused) == 2
        assert not any(isinstance(e, Results) for e in events)

    def test_parallel_calls_run_together(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(
                    call("c1", "search_titles", genres=["Comedy"]),
                    call("c2", "search_titles", genres=["Drama"]),
                )
            ]
        )
        # Each call waits until both have started; run one after the other, it would hang.
        tools = StubTools({"search_titles": listing(card(1))}, meet=2)

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert sum(isinstance(e, Status) for e in events) == 2
        assert sum(isinstance(e, Results) for e in events) == 2
        assert done(events).outcome == "listed"
        assert [h.text for h in texts(events) if h.kind == "heading"] == ["Comedies", "Dramas"]


class TestHistory:
    def test_the_last_eight_turns_with_older_results_compacted(
        self, session_factory: Factory, catalog: Seeded
    ) -> None:
        user, conversation = new_member(session_factory)
        with session_factory() as session:
            row = session.get(ChatConversation, conversation)
            assert row is not None
            for n in range(10):
                store.append_turn(
                    session,
                    row,
                    message=f"question {n}",
                    reply=f"answer {n}",
                    result_ids=[catalog.fauda],
                    outcome="listed",
                )
        model = FakeChatModel([tools_turn(call("c1", "search_titles"))])
        tools = StubTools({"search_titles": listing(card(1))})

        asyncio.run(
            collect(
                make_deps(session_factory, model, tools),
                make_input(user, conversation, "another"),
            )
        )

        messages = model.requests[0].messages
        users = [m for m in messages if isinstance(m, UserText)]
        assert [u.text for u in users[:-1]] == [f"question {n}" for n in range(2, 10)]
        assistants = [m for m in messages if isinstance(m, AssistantText)]
        assert len(assistants) == 8
        assert f'[{catalog.fauda}, "Fauda", 2015]' in assistants[0].text
        assert "[[" not in assistants[0].text

    def test_context_goes_in_the_user_message_never_the_prefix(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "search_titles"))])
        tools = StubTools({"search_titles": listing(card(1))})

        asyncio.run(
            collect(
                make_deps(session_factory, model, tools),
                make_input(user, conversation, "comedies", "he"),
            )
        )

        request = model.requests[0]
        assert request.system == PREFIX
        last = request.messages[-1]
        assert isinstance(last, UserText)
        assert last.text == (
            "[Today: 2026-12-05. UI language: he. Saved services: Netflix.]\ncomedies"
        )


class TestEnds:
    def test_toggle_off_between_steps_stops_the_turn(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        on = {"value": True}
        model = FakeChatModel(
            [
                tools_turn(call("c1", "find", query="Fauda")),
                tools_turn(call("c2", "similar_to", title_id=1)),
            ]
        )
        tools = StubTools(
            {"find": lookup((1, "Fauda"))}, on_call=lambda name: on.update(value=False)
        )

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, toggle_on=lambda: on["value"]),
                make_input(user, conversation),
            )
        )

        assert len(model.requests) == 1  # no second model call
        assert done(events).outcome == "stopped"
        assert [t.outcome for t in stored(session_factory)] == ["stopped"]

    def test_toggle_off_before_the_first_step(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([])

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, StubTools(), toggle_on=lambda: False),
                make_input(user, conversation),
            )
        )

        assert kinds(events) == ["TurnStarted", "Done"]
        assert done(events).outcome == "stopped"

    def test_disconnect_closes_the_model_stream(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = HangingModel([], hang_from=0)
        deps = make_deps(session_factory, model, StubTools())

        async def go() -> None:
            task = asyncio.ensure_future(collect(deps, make_input(user, conversation)))
            await asyncio.wait_for(model.opened.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(go())

        assert model.closed
        assert [t.outcome for t in stored(session_factory)] == ["cancelled"]

    def test_closing_the_generator_records_a_cancelled_turn(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "search_titles"))])
        tools = StubTools({"search_titles": listing(card(1))})

        async def go() -> None:
            events = run_turn(
                make_deps(session_factory, model, tools), make_input(user, conversation)
            )
            await anext(events)  # the turn event, then the client leaves
            await events.aclose()

        asyncio.run(go())

        assert [t.outcome for t in stored(session_factory)] == ["cancelled"]

    def test_a_slow_tool_cuts_the_turn_off(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "search_titles"))])
        tools = StubTools({"search_titles": listing(card(1))}, delay=5)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, deadline_seconds=0.2),
                make_input(user, conversation),
            )
        )

        assert done(events).outcome == "truncated"
        assert [t.kind for t in texts(events)] == ["notice"]

    def test_the_cut_off_keeps_the_cards_already_sent(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        # Advice mode: the cards go out, then the explaining call never answers.
        model = HangingModel([tools_turn(call("c1", "search_titles", **COMEDY))], hang_from=1)
        tools = StubTools({"search_titles": listing(card(1, "Fauda"), card(2, "Foxtrot"))})
        profile = make_profile(advice=True, max_steps=2)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile, deadline_seconds=0.3),
                make_input(user, conversation),
            )
        )

        assert done(events).outcome == "truncated"
        assert sum(isinstance(e, Results) for e in events) == 1
        assert model.closed
        assert [t.result_ids for t in stored(session_factory)] == [[1, 2]]

    def test_an_unavailable_runtime_is_an_error_event(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)

        class Down(FakeChatModel):
            async def stream(self, request: Any) -> Any:
                raise ModelUnavailable("refused")

        events = asyncio.run(
            collect(
                make_deps(session_factory, Down([]), StubTools()), make_input(user, conversation)
            )
        )

        assert kinds(events) == ["TurnStarted", "Failed", "Done"]
        failed = events[1]
        assert isinstance(failed, Failed)
        assert failed.code == "unavailable"
        assert done(events).outcome == "unavailable"
        with session_factory() as session:
            usage = store.usage_for_day(session, user)
            assert usage is None or usage.turns == 0  # the member spent nothing

    def test_a_tool_that_raises_is_an_error_result_not_a_crash(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [tools_turn(call("c1", "find", query="x")), tools_turn(call("c2", "search_titles"))]
        )

        class Broken(StubTools):
            async def call(self, token: str, name: str, arguments: dict[str, Any]) -> ToolResult:
                if name == "find":
                    raise RuntimeError("boom")
                return listing(card(1))

        events = asyncio.run(
            collect(make_deps(session_factory, model, Broken()), make_input(user, conversation))
        )

        assert done(events).outcome == "listed"
        second = model.requests[1].messages
        assert any(isinstance(m, ToolResultMessage) and m.is_error for m in second)


class TestAdviceMode:
    def test_a_second_call_explains_the_picks(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "taste_profile")),
                tools_turn(call("c2", "recommendations", genres=["Comedy"])),
                Turn((TextDelta("Start with [[1]]: it matches your 9 for Veep. Skip [[99]]."),)),
            ],
            capabilities=make_profile(advice=True, max_steps=3).capabilities,
        )
        tools = StubTools({"recommendations": listing(card(1, "Fauda"), card(2, "Foxtrot"))})
        profile = make_profile(advice=True, max_steps=3)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation),
            )
        )

        assert len(model.requests) == 3
        assert model.requests[2].tools == ()  # explaining, not searching
        assert model.requests[0].tools != ()
        by_kind = {t.kind: t for t in texts(events)}
        assert set(by_kind) == {"heading", "answer"}  # no server "why" in advice mode
        answer = by_kind["answer"]
        assert answer.text == "Start with Fauda: it matches your 9 for Veep. Skip."
        assert [(link.id, answer.text[link.start : link.end]) for link in answer.links] == [
            (1, "Fauda")
        ]
        assert done(events).outcome == "answered"
        assert stored(session_factory)[0].reply.endswith(answer.text)

    def test_the_explanation_is_plain_and_cut_at_700(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        long = "**Great** [[1]] `code` https://x.example/a " + "word " * 300
        model = FakeChatModel([tools_turn(call("c1", "search_titles")), Turn((TextDelta(long),))])
        tools = StubTools({"search_titles": listing(card(1, "Fauda"))})
        profile = make_profile(advice=True, max_steps=2)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation),
            )
        )

        answer = next(t for t in texts(events) if t.kind == "answer")
        assert len(answer.text) <= 700
        assert answer.text.startswith("Great Fauda code")
        assert "http" not in answer.text and "*" not in answer.text and "`" not in answer.text

    def test_free_text_without_tools_is_shown_in_advice_mode(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([Turn((TextDelta("I can compare two titles if you name them."),))])

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, StubTools(), profile=make_profile(advice=True)),
                make_input(user, conversation),
            )
        )

        assert [t.kind for t in texts(events)] == ["answer"]
        assert done(events).outcome == "answered"

    def test_without_a_step_left_the_server_still_writes_the_heading(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel([tools_turn(call("c1", "search_titles", genres=["Comedy"]))])
        tools = StubTools({"search_titles": listing(card(1))})
        profile = make_profile(advice=True, max_steps=1)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation),
            )
        )

        assert [t.kind for t in texts(events)] == ["heading"]
        assert done(events).outcome == "listed"


class TestGrounding:
    def test_an_id_no_tool_returned_stays_plain(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        model = FakeChatModel(
            [
                tools_turn(call("c1", "search_titles")),
                Turn((TextDelta("Try [[1]] or [[777]] tonight."),)),
            ]
        )
        tools = StubTools({"search_titles": listing(card(1, "Fauda"))})
        profile = make_profile(advice=True, max_steps=2)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation),
            )
        )

        answer = next(t for t in texts(events) if t.kind == "answer")
        assert answer.text == "Try Fauda or tonight."
        assert [link.id for link in answer.links] == [1]

    def test_ids_shown_in_earlier_turns_of_the_conversation_still_link(
        self, session_factory: Factory, catalog: Seeded
    ) -> None:
        user, conversation = new_member(session_factory)
        with session_factory() as session:
            row = session.get(ChatConversation, conversation)
            assert row is not None
            store.append_turn(
                session, row, message="hi", reply="r", result_ids=[catalog.foxtrot], outcome="x"
            )
        model = FakeChatModel([Turn((TextDelta(f"What about [[{catalog.foxtrot}]]?"),))])

        events = asyncio.run(
            collect(make_deps(session_factory, model, StubTools()), make_input(user, conversation))
        )

        question = next(t for t in texts(events) if t.kind == "question")
        assert question.text == "What about Foxtrot?"
        assert [link.id for link in question.links] == [catalog.foxtrot]


class TestRecords:
    def test_the_turn_and_the_usage_day_are_recorded_with_timings(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        usage = Usage(input=1000, cached_read=400, output=50)
        model = FakeChatModel([tools_turn(call("c1", "search_titles", **COMEDY), usage=usage)])
        tools = StubTools({"search_titles": listing(card(1), card(2))})
        price = ChatPrice(input=2_000_000, cached_read=0, cache_write=0, output=4_000_000)
        profile = make_profile(price=price)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation, "funny things"),
            )
        )

        (turn,) = stored(session_factory)
        assert done(events).turn_id == turn.id
        assert (turn.message, turn.outcome, turn.profile_key) == ("funny things", "listed", "local")
        assert turn.result_ids == [1, 2]
        assert turn.tool_calls == [{"name": "search_titles", "args": COMEDY}]
        assert turn.reply.startswith("Comedies on your services")
        assert (turn.input_tokens, turn.cached_tokens, turn.output_tokens) == (1000, 400, 50)
        assert turn.cost_micro_usd == 2000 + 200
        assert turn.ms_first_cards is not None and turn.ms_done is not None
        assert turn.ms_first_cards <= turn.ms_done
        assert turn.ms_queued is not None
        with session_factory() as session:
            day = session.scalars(select(ChatUsageDay)).one()
            assert (day.user_id, day.turns, day.cost_micro_usd) == (user, 1, 2200)

    def test_a_deleted_conversation_does_not_break_the_stream(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        with session_factory() as session:
            store.delete_conversation(session, user, conversation)
        model = FakeChatModel([tools_turn(call("c1", "search_titles"))])
        tools = StubTools({"search_titles": listing(card(1))})

        events = asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        assert done(events).turn_id is None


def test_events_are_json_ready() -> None:
    import json

    started = TurnStarted(3, "Local", "he")
    assert json.loads(json.dumps(started.data())) == {
        "conversation_id": 3,
        "profile": "Local",
        "lang": "he",
    }
    assert Done("listed", 1, 5).name == "done"


class TestSlowModel:
    """A big tool result on a slow profile, and a model that times out (#231)."""

    def test_the_model_reads_a_compact_result_while_the_cards_stay(
        self, session_factory: Factory
    ) -> None:
        user, conversation = new_member(session_factory)
        big = json.dumps(
            {
                "total": 30,
                "results": [
                    {
                        "id": i,
                        "name": f"Title {i}",
                        "year": 2000,
                        "score": 7.0,
                        "overview": "x" * 90,
                    }
                    for i in range(30)
                ],
            }
        )
        cards = [card(i, f"Title {i}") for i in range(1, 4)]
        tools = StubTools({"my_lists": ToolResult(big, cards)})
        model = FakeChatModel([tools_turn(call("c1", "my_lists")), Turn((), Usage(), "done")])
        profile = make_profile(max_tool_result_chars=800)

        events = asyncio.run(
            collect(
                make_deps(session_factory, model, tools, profile=profile),
                make_input(user, conversation),
            )
        )

        sent = [m for m in model.requests[1].messages if isinstance(m, ToolResultMessage)]
        assert len(sent) == 1
        assert len(sent[0].content) <= 800 < len(big)
        assert "overview" not in sent[0].content
        json.loads(sent[0].content)
        assert [e for e in events if isinstance(e, Results)] == []  # not a listing tool
        assert tools.calls[0][1] == "my_lists"

    def test_without_a_budget_the_model_reads_everything(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)
        big = json.dumps({"things": ["x" * 50 for _ in range(60)]})
        tools = StubTools({"my_lists": ToolResult(big, [])})
        model = FakeChatModel([tools_turn(call("c1", "my_lists")), Turn((), Usage(), "done")])

        asyncio.run(
            collect(make_deps(session_factory, model, tools), make_input(user, conversation))
        )

        sent = [m for m in model.requests[1].messages if isinstance(m, ToolResultMessage)]
        assert sent[0].content == big

    @pytest.mark.parametrize(
        ("lang", "text"),
        [
            ("en", "That took too long. Try a shorter or more specific request."),
            ("he", "זה לקח יותר מדי זמן. נסו בקשה קצרה או ספציפית יותר."),
        ],
    )
    def test_a_timeout_is_its_own_outcome_and_notice(
        self, session_factory: Factory, lang: str, text: str
    ) -> None:
        user, conversation = new_member(session_factory)

        class Slow(FakeChatModel):
            async def stream(self, request: Any) -> Any:
                raise ModelTimeout("slow", 60)

        events = asyncio.run(
            collect(
                make_deps(session_factory, Slow([]), StubTools()),
                make_input(user, conversation, lang=lang),
            )
        )

        failed = events[1]
        assert isinstance(failed, Failed)
        assert (failed.code, failed.message) == ("timeout", text)
        assert done(events).outcome == "timeout"
        assert [t.outcome for t in stored(session_factory)] == ["timeout"]

    def test_a_refused_connection_is_still_unavailable(self, session_factory: Factory) -> None:
        user, conversation = new_member(session_factory)

        class Down(FakeChatModel):
            async def stream(self, request: Any) -> Any:
                raise ModelUnavailable("refused")

        events = asyncio.run(
            collect(
                make_deps(session_factory, Down([]), StubTools()), make_input(user, conversation)
            )
        )
        assert done(events).outcome == "unavailable"
