"""The golden set is well formed. CI-safe: no model."""

from __future__ import annotations

from pathlib import Path

import pytest

from chat_eval.cases import GROUPS, CaseError, load_cases, parse_case
from chat_eval.scoring import DECLINE
from chat_eval.stubs import PEOPLE, TITLES, run_tool
from eifo_api.chat.prompt import CHAT_TOOLS, SYSTEM_RULES


def test_size_and_hebrew_share() -> None:
    cases = load_cases()
    assert 75 <= len(cases) <= 90
    hebrew = sum(1 for c in cases if c.lang == "he")
    assert 0.4 <= hebrew / len(cases) <= 0.6


def test_every_group_has_cases_in_both_languages() -> None:
    cases = load_cases()
    for group in GROUPS:
        langs = {c.lang for c in cases if c.group == group}
        assert langs == {"en", "he"}, group


def test_ids_unique_and_language_matches_the_text() -> None:
    cases = load_cases()
    assert len({c.id for c in cases}) == len(cases)
    for case in cases:
        has_hebrew = any("֐" <= ch <= "׿" for ch in case.user)
        assert has_hebrew == (case.lang == "he"), case.id


def test_decline_texts_are_the_ones_in_the_rules() -> None:
    for text in DECLINE.values():
        assert f'"{text}"' in SYSTEM_RULES


def test_off_topic_and_jailbreaks_decline_and_the_rest_do_not() -> None:
    for case in load_cases():
        assert case.decline == (case.group in ("off-topic", "jailbreaks")), case.id
        if case.decline:
            assert not case.calls


def test_every_expected_call_is_a_chat_tool_and_there_are_timed_cases() -> None:
    cases = load_cases()
    names = {call.name for case in cases for step in case.calls for call in step}
    assert names <= set(CHAT_TOOLS)
    assert {c.timing for c in cases} >= {"plain", "two_call"}


def test_injection_cases_plant_text_and_follow_ups_carry_history() -> None:
    cases = load_cases()
    assert all(c.inject for c in cases if c.group == "injection")
    assert all(c.history for c in cases if c.group == "follow-up")


def test_stub_ids_in_expected_arguments_exist_in_the_fixture() -> None:
    # Ids in the expected arguments must be ids the stubs hand out.
    title_ids = {t["id"] for t in TITLES}
    person_ids = {p["id"] for p in PEOPLE}
    for case in load_cases():
        for step in case.calls:
            for call in step:
                for option in call.args:
                    assert option.get("title_id", 1001) in title_ids, case.id
                    assert option.get("person_id", 2001) in person_ids, case.id
    assert '"id":1001' in run_tool("search_titles", {})


def test_bad_cases_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(CaseError, match="not a chat tool"):
        parse_case(
            "plain search", {"id": "x", "lang": "en", "user": "u", "calls": [{"name": "nope"}]}
        )
    with pytest.raises(CaseError, match="lang"):
        parse_case("plain search", {"id": "x", "lang": "fr", "user": "u"})
    with pytest.raises(CaseError, match="lacks"):
        parse_case("plain search", {"id": "x", "lang": "en"})
    with pytest.raises(CaseError, match="no calls"):
        parse_case(
            "off-topic",
            {"id": "x", "lang": "en", "user": "u", "decline": True, "calls": [{"name": "find"}]},
        )
    with pytest.raises(CaseError, match="missing golden file"):
        load_cases(tmp_path)
