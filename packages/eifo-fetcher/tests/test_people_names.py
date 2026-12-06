# ruff: noqa: RUF001 - Hebrew letters that look like Latin ones are the point
"""Hebrew names for people: the TMDB lookup, the queue, and the backfill."""

from __future__ import annotations

from typing import Any

import pytest
import respx
from live import LiveApi

from eifo_core.enums import CreditRole, OfferType, SourceKind, TitleKind
from eifo_core.models import Availability, Credit, Person, Source, Title
from eifo_core.settings import Settings, get_settings
from eifo_fetcher.cli import EXIT_OK, EXIT_PARTIAL, main
from eifo_fetcher.http import HttpClient
from eifo_fetcher.people_names import (
    MAX_CONSECUTIVE_FAILURES,
    describe_coverage,
    fill_people_names,
    tmdb_rate,
)
from eifo_fetcher.tmdb import BASE_URL, TmdbClient

TARANTINO = "קוונטין טרנטינו"


@pytest.fixture
def tmdb(http: HttpClient) -> TmdbClient:
    return TmdbClient(http, "test-key")


def person_payload(
    translated: str | None = None,
    also_known_as: list[str] | None = None,
    *,
    language: str = "he",
) -> dict[str, Any]:
    translations = []
    if translated is not None:
        translations.append({"iso_639_1": language, "data": {"name": translated}})
    return {
        "id": 1,
        "name": "Quentin Tarantino",
        "also_known_as": also_known_as or [],
        "translations": {"translations": translations},
    }


class TestPersonNames:
    @respx.mock
    def test_the_hebrew_translation_is_the_name(self, tmdb: TmdbClient) -> None:
        route = respx.get(f"{BASE_URL}/person/59053").respond(
            json=person_payload(TARANTINO, ["טרנטינו", "Quentin"])
        )

        names = tmdb.person_names(59053)

        assert names.name_he == TARANTINO
        assert names.aliases_he == ["טרנטינו"]
        assert route.calls.last.request.url.params["append_to_response"] == "translations"

    @respx.mock
    def test_also_known_as_is_the_fallback(self, tmdb: TmdbClient) -> None:
        respx.get(f"{BASE_URL}/person/2").respond(
            json=person_payload(None, ["Quent", "קוונטין", "טרנטינו"])
        )

        names = tmdb.person_names(2)

        assert names.name_he == "קוונטין"
        assert names.aliases_he == ["טרנטינו"]

    @respx.mock
    def test_a_latin_name_in_the_hebrew_translation_is_not_hebrew(self, tmdb: TmdbClient) -> None:
        respx.get(f"{BASE_URL}/person/3").respond(
            json=person_payload("Quentin Tarantino", ["טרנטינו"])
        )

        names = tmdb.person_names(3)

        assert names.name_he == "טרנטינו"

    @respx.mock
    def test_a_person_with_no_hebrew_has_none(self, tmdb: TmdbClient) -> None:
        respx.get(f"{BASE_URL}/person/4").respond(
            json=person_payload("Quentin", ["Quent"], language="fr")
        )

        names = tmdb.person_names(4)

        assert names.name_he is None
        assert names.aliases_he == []

    @respx.mock
    def test_a_missing_translations_block_is_tolerated(self, tmdb: TmdbClient) -> None:
        respx.get(f"{BASE_URL}/person/5").respond(json={"id": 5, "also_known_as": None})

        assert tmdb.person_names(5).name_he is None


def seed(live: LiveApi, count: int = 3) -> list[int]:
    """People with TMDB ids; the first has the most credits on a title on offer."""
    with live.session() as session:
        source = Source(
            key="mako", name="Mako", kind=SourceKind.FREE, website_url="https://mako.co.il"
        )
        session.add(source)
        title = Title(type=TitleKind.MOVIE, name_en="Pulp", year=1994)
        other = Title(type=TitleKind.MOVIE, name_en="Gone", year=1990)
        session.add_all([title, other])
        session.flush()
        session.add(Availability(title_id=title.id, source_id=source.id, offer_type=OfferType.FREE))
        people = [Person(tmdb_id=100 + i, name_en=f"Person {i}") for i in range(count)]
        session.add_all(people)
        session.flush()
        # The first person is on two titles on offer, the last on one that is
        # not offered, the rest on none at all.
        session.add(
            Credit(
                title_id=title.id,
                person_id=people[0].id,
                role=CreditRole.CAST,
                character="A",
                source="tmdb",
            )
        )
        session.add(
            Credit(
                title_id=title.id, person_id=people[0].id, role=CreditRole.DIRECTOR, source="tmdb"
            )
        )
        session.add(
            Credit(
                title_id=other.id,
                person_id=people[-1].id,
                role=CreditRole.CAST,
                character="B",
                source="tmdb",
            )
        )
        session.commit()
        return [p.id for p in people]


def names_for(*, he: dict[int, str | None]) -> None:
    for tmdb_id, name in he.items():
        respx.get(f"{BASE_URL}/person/{tmdb_id}").respond(json=person_payload(name))


class TestFillPeopleNames:
    @respx.mock
    def test_most_credited_first_and_the_names_are_stored(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        ids = seed(live_api)
        names_for(he={100: TARANTINO, 101: None, 102: "ספילברג"})

        tally = fill_people_names(api, tmdb, limit=None)

        assert (tally.asked, tally.named, tally.failed) == (3, 2, 0)
        order = [call.request.url.path for call in respx.calls]
        assert order[0].endswith("/person/100")
        with live_api.session() as session:
            first, middle, last = (session.get(Person, i) for i in ids)
            assert first is not None and middle is not None and last is not None
            assert first.name_he == TARANTINO
            assert first.search_he == "קוונטינ טרנטינו"
            assert middle.name_he is None
            assert middle.names_checked_at is not None
            assert last.name_he == "ספילברג"

    @respx.mock
    def test_a_hebrew_name_already_held_is_never_replaced(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        ids = seed(live_api, 1)
        with live_api.session() as session:
            person = session.get(Person, ids[0])
            assert person is not None
            person.name_he = "קיים"
            session.commit()
        names_for(he={100: TARANTINO})

        fill_people_names(api, tmdb, limit=None)

        with live_api.session() as session:
            person = session.get(Person, ids[0])
            assert person is not None
            assert person.name_he == "קיים"
            assert person.names_checked_at is not None

    @respx.mock
    def test_it_resumes_where_it_stopped(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        seed(live_api)
        names_for(he={100: "א", 101: "ב", 102: "ג"})

        first = fill_people_names(api, tmdb, limit=2)
        second = fill_people_names(api, tmdb, limit=None)
        third = fill_people_names(api, tmdb, limit=None)

        assert (first.asked, second.asked, third.asked) == (2, 1, 0)
        assert len(respx.calls) == 3

    @respx.mock
    def test_a_failed_lookup_is_left_for_next_time(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        ids = seed(live_api)
        respx.get(f"{BASE_URL}/person/100").respond(400)
        names_for(he={101: "ב", 102: "ג"})

        tally = fill_people_names(api, tmdb, limit=None)

        assert (tally.asked, tally.failed) == (2, 1)
        with live_api.session() as session:
            failed = session.get(Person, ids[0])
            assert failed is not None
            assert failed.names_checked_at is None
        # and it is still the head of the queue
        assert [row["id"] for row in api.people_wanted()] == [ids[0]]

    @respx.mock
    def test_a_person_tmdb_no_longer_has_is_closed(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        seed(live_api, 1)
        respx.get(f"{BASE_URL}/person/100").respond(404)

        tally = fill_people_names(api, tmdb, limit=None)

        assert (tally.asked, tally.failed) == (1, 0)
        assert api.people_wanted() == []

    @respx.mock
    def test_it_gives_up_when_tmdb_keeps_failing(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        seed(live_api, MAX_CONSECUTIVE_FAILURES + 5)
        respx.get(url__regex=rf"{BASE_URL}/person/\d+").respond(400)

        tally = fill_people_names(api, tmdb, limit=None)

        assert tally.stopped_early
        assert tally.failed == MAX_CONSECUTIVE_FAILURES

    @respx.mock
    def test_other_spellings_are_kept_and_merged(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        ids = seed(live_api, 1)
        respx.get(f"{BASE_URL}/person/100").respond(json=person_payload(TARANTINO, ["טרנטינו"]))
        fill_people_names(api, tmdb, limit=None)
        api.store_people_names(
            [{"person_id": ids[0], "name_he": None, "aliases_he": ["טרנטינו", "קוונטין ט"]}]
        )

        with live_api.session() as session:
            person = session.get(Person, ids[0])
            assert person is not None
            assert person.aliases_he == "טרנטינו | קוונטין ט"

    @respx.mock
    def test_it_asks_for_a_limit_and_no_more(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        seed(live_api, 5)
        names_for(he={100 + i: "ש" for i in range(5)})

        tally = fill_people_names(api, tmdb, limit=2, page=1)

        assert tally.asked == 2
        assert len(respx.calls) == 2


class TestCoverage:
    @respx.mock
    def test_the_report_counts_who_has_a_hebrew_name(
        self, live_api: LiveApi, api: Any, tmdb: TmdbClient
    ) -> None:
        seed(live_api)
        names_for(he={100: TARANTINO, 101: None, 102: "ספילברג"})
        fill_people_names(api, tmdb, limit=None)

        coverage = api.people_names_coverage()

        # Credits on a title that is offered: only the first person. The last
        # is credited on a title nobody offers.
        assert coverage["people"] == 3
        assert coverage["with_name_he"] == 2
        assert coverage["unchecked"] == 0
        assert coverage["on_israeli_services"] == 1
        assert coverage["on_israeli_services_with_name_he"] == 1
        assert (coverage["top"], coverage["top_with_name_he"]) == (1, 1)
        lines = describe_coverage(coverage)
        assert lines[0].startswith("people with a Hebrew name: 2 of 3")
        assert "100.0%" in lines[1]

    def test_an_empty_catalog_reports_without_dividing_by_zero(self, api: Any) -> None:
        lines = describe_coverage(api.people_names_coverage())

        assert any("n/a" in line for line in lines)


def test_the_tmdb_rate_prefers_the_enrich_rate_limit() -> None:
    plain = Settings(_env_file=None)
    assert tmdb_rate(plain) == plain.tmdb.rate_limit_rps

    slowed = Settings(_env_file=None, enrich={"rate_limits": {"tmdb": 2.5}})
    assert tmdb_rate(slowed) == 2.5


class TestCommand:
    @respx.mock
    def test_it_prints_what_it_did(
        self,
        api_everywhere: LiveApi,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("EIFO_TMDB_API_KEY", "k")
        get_settings.cache_clear()
        seed(api_everywhere, 2)
        names_for(he={100: TARANTINO, 101: None})

        assert main(["people-names"]) == EXIT_OK

        out = capsys.readouterr().out
        assert "asked TMDB about 2 people: 1 got a Hebrew name" in out
        assert "people with a Hebrew name: 1 of 2" in out

    @respx.mock
    def test_failures_are_a_partial_exit(
        self,
        api_everywhere: LiveApi,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        monkeypatch.setenv("EIFO_TMDB_API_KEY", "k")
        get_settings.cache_clear()
        seed(api_everywhere, 1)
        respx.get(f"{BASE_URL}/person/100").respond(400)

        assert main(["people-names", "--limit", "5"]) == EXIT_PARTIAL
        assert "1 failed" in capsys.readouterr().out
