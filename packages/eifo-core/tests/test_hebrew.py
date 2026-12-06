# ruff: noqa: RUF001 - Hebrew letters that look like Latin ones are the point
"""Folding Hebrew names so that spellings differing only in form are one."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from eifo_core.hebrew import fold_he, has_hebrew, join_aliases, search_text, split_aliases
from eifo_core.models import Person
from eifo_core.people import get_or_create_person


@pytest.mark.parametrize(
    ("typed", "folded"),
    [
        ("ן", "נ"),
        ("ם", "מ"),
        ("ץ", "צ"),
        ("ף", "פ"),
        ("ך", "כ"),
        ("טרנטינו", "טרנטינו"),
        ("פרנקלין", "פרנקלינ"),
        ("ג'ורג'", "גורג"),
        ("שָׁלוֹם", "שלומ"),
    ],
)
def test_fold_he(typed: str, folded: str) -> None:
    assert fold_he(typed) == folded


def test_both_spellings_of_a_final_letter_fold_together() -> None:
    assert fold_he("פרנקלין") == fold_he("פרנקלינ")
    assert fold_he("אברהם") == fold_he("אברהמ")


def test_has_hebrew() -> None:
    assert has_hebrew("קוונטין Tarantino")
    assert not has_hebrew("Tarantino")
    assert not has_hebrew(None)


def test_search_text_joins_name_and_aliases() -> None:
    assert search_text(None, None) is None
    assert search_text("דן", "דני | דנן") == "דנ דני | דננ"


def test_aliases_round_trip() -> None:
    joined = join_aliases(["דני", " דני ", "דנה", ""])
    assert joined == "דני | דנה"
    assert split_aliases(joined) == ["דני", "דנה"]
    assert join_aliases([]) is None
    assert split_aliases(None) == []


def test_person_search_he_follows_the_names(session: Session) -> None:
    person = get_or_create_person(session, tmdb_id=1, name_en="Ben Franklin", name_he="פרנקלין")
    assert person is not None
    session.flush()
    assert person.search_he == "פרנקלינ"

    person.aliases_he = "בנימין"
    session.flush()
    assert person.search_he == "פרנקלינ בנימינ"

    person.name_he = None
    person.aliases_he = None
    session.flush()
    assert person.search_he is None


def test_get_or_create_never_overwrites_an_existing_hebrew_name(session: Session) -> None:
    first = get_or_create_person(session, tmdb_id=2, name_en="Someone", name_he="ראשון")
    again = get_or_create_person(session, tmdb_id=2, name_en="Someone", name_he="שני")
    assert first is again
    assert isinstance(again, Person)
    assert again.name_he == "ראשון"
