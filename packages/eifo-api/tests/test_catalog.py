"""The catalog endpoints: filters, search, sorting, paging and detail."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from fastapi.testclient import TestClient
from seed import NOW, Seeded
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from eifo_api.routers import catalog as catalog_router
from eifo_core.enums import (
    CreditRole,
    FetchPhase,
    FetchStatus,
    OfferType,
    SourceKind,
    TitleKind,
)
from eifo_core.models import Availability, Credit, FetchRun, Person, Source, Title


def names(payload: dict) -> list[str]:
    """Display names of the returned cards, Hebrew preferred."""
    return [item["name_he"] or item["name_en"] for item in payload["items"]]


def ids(payload: dict) -> list[int]:
    return [item["id"] for item in payload["items"]]


def arrivals(payload: dict) -> list[tuple[int, str]]:
    """Each arrival as the pair it really is: a title, and the service it hit."""
    return [(item["title"]["id"], item["source_key"]) for item in payload["items"]]


def _also_on_mako(session_factory: sessionmaker[Session], title_id: int, source_id: int) -> None:
    """Put a title on a second, still-current service."""
    with session_factory() as session:
        session.add(
            Availability(
                title_id=title_id,
                source_id=source_id,
                offer_type=OfferType.FREE,
                first_seen=NOW,
                last_seen=NOW,
            )
        )
        session.commit()


class TestAvailabilityFilter:
    def test_defaults_to_what_can_be_watched_now(self, client: TestClient, catalog: Seeded) -> None:
        """Only titles currently offered by a source we still track."""
        body = client.get("/api/v1/titles").json()

        assert ids(body) == [catalog.fauda]
        assert body["total"] == 1

    def test_a_title_only_on_a_retired_source_is_not_current(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Leftovers on an untracked source are history, not somewhere to send you."""
        assert catalog.shtisel not in ids(client.get("/api/v1/titles").json())

    def test_any_includes_titles_that_went_away(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"available": "any"}).json()

        assert catalog.foxtrot in ids(body)
        assert catalog.shtisel in ids(body)

    def test_gone_returns_only_lapsed_availability(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"available": "gone"}).json()

        assert ids(body) == [catalog.foxtrot]

    def test_a_title_still_playing_elsewhere_has_not_gone(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """It moved, it did not leave: Kung Fu Panda left Netflix for Disney+."""
        _also_on_mako(session_factory, catalog.foxtrot, catalog.mako)

        gone = client.get("/api/v1/titles", params={"available": "gone"}).json()
        current = client.get("/api/v1/titles", params={"available": "current"}).json()

        assert catalog.foxtrot not in ids(gone)
        assert catalog.foxtrot in ids(current)

    def test_gone_from_the_services_asked_about_still_counts(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """Narrowed to one service, "what left" means what left that service."""
        _also_on_mako(session_factory, catalog.foxtrot, catalog.mako)

        body = client.get(
            "/api/v1/titles", params={"available": "gone", "sources": "netflix_il"}
        ).json()

        assert ids(body) == [catalog.foxtrot]

    def test_a_title_on_nothing_is_never_current(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"available": "any"}).json()

        assert catalog.orphan not in ids(body)


class TestWhatsNew:
    """Arrivals belong to the service they arrived on, not to the title."""

    def test_lists_arrivals_newest_first(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/whats-new").json()

        assert arrivals(body) == [(catalog.fauda, "mako"), (catalog.fauda, "netflix_il")]
        assert body["total"] == 2

    def test_an_arrival_belongs_to_one_service(self, client: TestClient, catalog: Seeded) -> None:
        """A title long on one service is still news on the one that just added it."""
        body = client.get("/api/v1/whats-new", params={"sources": "mako"}).json()

        assert arrivals(body) == [(catalog.fauda, "mako")]

    def test_leaves_out_what_cannot_be_watched_now(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Arrived and left again is not news anybody can act on."""
        listed = [title_id for title_id, _ in arrivals(client.get("/api/v1/whats-new").json())]

        assert catalog.foxtrot not in listed  # gone from Netflix
        assert catalog.shtisel not in listed  # only on a source we no longer track

    def test_two_offers_on_one_service_are_one_arrival(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """A film to rent and to buy arrived once: the day the first of them did."""
        with session_factory() as session:
            session.add(
                Availability(
                    title_id=catalog.fauda,
                    source_id=catalog.netflix,
                    offer_type=OfferType.BUY,
                    first_seen=NOW,
                    last_seen=NOW,
                )
            )
            session.commit()

        body = client.get("/api/v1/whats-new", params={"sources": "netflix_il"}).json()

        assert arrivals(body) == [(catalog.fauda, "netflix_il")]
        # The stream offer, a hundred days old - not today's second listing.
        assert body["items"][0]["added_at"].startswith("2026-04-29")

    def test_the_first_sweep_of_a_service_is_not_an_arrival(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """What a service was already carrying was found, not added."""
        with session_factory() as session:
            session.add(
                FetchRun(
                    source_key="mako",
                    phase=FetchPhase.SYNC,
                    status=FetchStatus.OK,
                    started_at=NOW - dt.timedelta(days=1, minutes=5),
                    finished_at=NOW - dt.timedelta(days=1),
                )
            )
            session.commit()

        body = client.get("/api/v1/whats-new").json()

        # Mako's own catalog predates the night Eifo first read it. Netflix has
        # no completed sync on record, so its offers are taken at face value.
        assert arrivals(body) == [(catalog.fauda, "netflix_il")]

    def test_names_the_service_it_arrived_on(self, client: TestClient, catalog: Seeded) -> None:
        first = client.get("/api/v1/whats-new").json()["items"][0]

        assert first["source_name"] == "Mako VOD (Keshet 12)"
        assert first["title"]["name_en"] == "Fauda"


class TestSourceFilter:
    def test_filters_to_one_service(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"sources": "mako"}).json()

        assert ids(body) == [catalog.fauda]

    def test_a_service_with_nothing_current_returns_nothing(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        assert client.get("/api/v1/titles", params={"sources": "free_tv"}).json()["total"] == 0

    def test_several_services_are_combined(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"sources": "netflix_il,mako"}).json()

        assert ids(body) == [catalog.fauda]

    def test_an_unknown_service_matches_nothing(self, client: TestClient, catalog: Seeded) -> None:
        assert client.get("/api/v1/titles", params={"sources": "nope"}).json()["total"] == 0


class TestTextSearch:
    def test_finds_a_title_by_its_hebrew_name(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"q": "פאודה", "available": "any"}).json()

        assert ids(body) == [catalog.fauda]

    def test_finds_the_same_title_by_its_english_name(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """One index, either language - the S3 acceptance criterion."""
        body = client.get("/api/v1/titles", params={"q": "Fauda", "available": "any"}).json()

        assert ids(body) == [catalog.fauda]

    def test_search_is_case_insensitive(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"q": "fAuDa", "available": "any"}).json()

        assert ids(body) == [catalog.fauda]

    def test_matches_a_prefix_while_still_typing(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"q": "fau", "available": "any"}).json()

        assert ids(body) == [catalog.fauda]

    def test_searches_overviews_too(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"q": "undercover", "available": "any"}).json()

        assert ids(body) == [catalog.fauda]

    def test_a_hebrew_only_title_is_findable(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"q": "שטיסל", "available": "any"}).json()

        assert ids(body) == [catalog.shtisel]

    def test_an_unmatched_query_returns_an_empty_page(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"q": "zzzznothing"}).json()

        assert body["items"] == []
        assert body["total"] == 0

    def test_query_syntax_characters_do_not_break_search(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """FTS5 has its own grammar; raw input must never reach it unquoted."""
        for query in ['"', "AND", "fauda OR", "*", "NEAR(", "^x", '")']:
            response = client.get("/api/v1/titles", params={"q": query, "available": "any"})

            assert response.status_code == 200

    def test_punctuation_only_input_is_treated_as_no_filter(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"q": "!!!", "available": "any"}).json()

        assert body["total"] >= 1

    def test_search_reflects_an_edit(
        self, client: TestClient, catalog: Seeded, session_factory: object
    ) -> None:
        """The index is trigger-maintained, so an update must be searchable."""
        from eifo_core.models import Title

        with session_factory() as session:  # type: ignore[operator]
            title = session.get(Title, catalog.shtisel)
            title.name_en = "Shtisel"
            session.commit()

        body = client.get("/api/v1/titles", params={"q": "Shtisel", "available": "any"}).json()

        assert ids(body) == [catalog.shtisel]


class TestOtherFilters:
    def test_filters_by_kind(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"type": "movie", "available": "any"}).json()

        assert catalog.foxtrot in ids(body)
        assert catalog.fauda not in ids(body)

    def test_filters_by_genre(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get(
            "/api/v1/titles", params={"genres": str(catalog.drama), "available": "any"}
        ).json()

        assert set(ids(body)) == {catalog.fauda, catalog.foxtrot}

    def test_filters_by_year_range(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get(
            "/api/v1/titles",
            params={"year_min": 2016, "year_max": 2018, "available": "any"},
        ).json()

        assert ids(body) == [catalog.foxtrot]

    def test_filters_by_minimum_score(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"score_min": 90, "available": "any"}).json()

        assert ids(body) == [catalog.foxtrot]

    def test_filters_by_length(self, client: TestClient, catalog: Seeded) -> None:
        """Two hours free means a film that fits, not one that might."""
        body = client.get("/api/v1/titles", params={"runtime_max": 120, "available": "any"}).json()

        # Foxtrot runs 113 minutes; the orphan film's runtime is unknown.
        assert ids(body) == [catalog.foxtrot]

    def test_length_excludes_series(self, client: TestClient, catalog: Seeded) -> None:
        """What we hold for a series is one episode, which is a different claim."""
        body = client.get("/api/v1/titles", params={"runtime_max": 1000, "available": "any"}).json()

        assert catalog.fauda not in ids(body)
        assert catalog.shtisel not in ids(body)

    def test_a_malformed_genre_list_is_ignored_not_fatal(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        response = client.get("/api/v1/titles", params={"genres": "abc,,"})

        assert response.status_code == 200

    def test_an_invalid_enum_is_rejected(self, client: TestClient, catalog: Seeded) -> None:
        response = client.get("/api/v1/titles", params={"available": "nonsense"})

        assert response.status_code == 422


class TestSorting:
    def test_sorts_by_score_descending_by_default(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"available": "any"}).json()

        assert ids(body)[:2] == [catalog.foxtrot, catalog.fauda]

    def test_titles_without_a_score_sort_last(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"available": "any"}).json()

        assert ids(body)[-1] == catalog.shtisel

    def test_sorts_by_israeli_score(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get(
            "/api/v1/titles", params={"sort": "score_israeli", "available": "any"}
        ).json()

        assert ids(body)[0] == catalog.fauda

    def test_sorts_by_year(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"sort": "year", "available": "any"}).json()

        assert ids(body)[0] == catalog.foxtrot

    def test_sorts_by_name(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/titles", params={"sort": "name", "available": "any"}).json()

        assert names(body) == sorted(names(body))

    def test_sorts_by_when_it_became_available(self, client: TestClient, catalog: Seeded) -> None:
        """Newest arrival first, by when it appeared rather than when we stored it."""
        body = client.get(
            "/api/v1/titles", params={"sort": "recently_added", "available": "any"}
        ).json()

        assert ids(body)[0] == catalog.fauda


class TestSortDirection:
    """Every sort reads both ways; what the catalog does not know sorts last."""

    def _ids(self, client: TestClient, **params: object) -> list[int]:
        return ids(client.get("/api/v1/titles", params={"available": "any", **params}).json())

    def test_ascending_is_the_reverse_of_descending(self, client: TestClient) -> None:
        assert self._ids(client, sort="year", order="asc") == list(
            reversed(self._ids(client, sort="year", order="desc"))
        )

    def test_leaving_it_unset_answers_as_it_always_did(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Every URL written before this parameter existed keeps its meaning."""
        assert self._ids(client, sort="year") == self._ids(client, sort="year", order="desc")
        assert self._ids(client, sort="name") == self._ids(client, sort="name", order="asc")

    def test_the_worst_reviewed_can_be_asked_for(self, client: TestClient, catalog: Seeded) -> None:
        scored = self._ids(client, sort="score", order="asc")

        assert scored[0] == catalog.fauda  # the lower of the two scores
        assert scored.index(catalog.foxtrot) < scored.index(catalog.shtisel)

    def test_an_unscored_title_sorts_last_in_both_directions(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Asking for the worst reviewed must not answer with the unreviewed."""
        assert self._ids(client, sort="score", order="desc")[-1] == catalog.shtisel
        assert self._ids(client, sort="score", order="asc")[-1] == catalog.shtisel

    def test_a_title_with_no_year_sorts_last_in_both_directions(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """The 1,836 titles nobody has dated are the worst possible answer to
        "show me the oldest", which is what a naive ascending sort gives: SQLite
        sorts NULL lowest."""
        with session_factory() as session:
            session.get(Title, catalog.shtisel).year = None
            session.commit()

        assert self._ids(client, sort="year", order="asc")[-1] == catalog.shtisel
        assert self._ids(client, sort="year", order="desc")[-1] == catalog.shtisel

    def test_names_can_be_read_backwards(self, client: TestClient) -> None:
        forwards = self._ids(client, sort="name", order="asc")

        assert self._ids(client, sort="name", order="desc") == list(reversed(forwards))

    def test_an_unknown_direction_is_rejected(self, client: TestClient) -> None:
        response = client.get("/api/v1/titles", params={"sort": "year", "order": "sideways"})

        assert response.status_code == 422


class TestPaging:
    def test_pages_the_results(self, client: TestClient, catalog: Seeded) -> None:
        first = client.get("/api/v1/titles", params={"page_size": 1, "available": "any"}).json()
        second = client.get(
            "/api/v1/titles", params={"page_size": 1, "page": 2, "available": "any"}
        ).json()

        assert len(first["items"]) == 1
        assert ids(first) != ids(second)

    def test_total_counts_every_match_not_the_page(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"page_size": 1, "available": "any"}).json()

        assert body["total"] == 3

    def test_a_page_past_the_end_is_empty_not_an_error(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"page": 99, "available": "any"}).json()

        assert body["items"] == []

    def test_page_size_is_capped(self, client: TestClient, catalog: Seeded) -> None:
        assert client.get("/api/v1/titles", params={"page_size": 5000}).status_code == 422


class TestTitleCard:
    def _fauda(self, client: TestClient) -> dict:
        body = client.get("/api/v1/titles", params={"q": "Fauda", "available": "any"}).json()
        return body["items"][0]

    def test_carries_both_names_and_the_scores(self, client: TestClient, catalog: Seeded) -> None:
        card = self._fauda(client)

        assert card["name_he"] == "פאודה"
        assert card["name_en"] == "Fauda"
        assert card["score"] == 85
        assert card["score_israeli"] == 89

    def test_poster_is_a_servable_url(self, client: TestClient, catalog: Seeded) -> None:
        assert self._fauda(client)["poster_url"] == "/images/posters/1/w500.jpg"

    def test_embeds_availability_so_a_grid_is_one_request(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        card = self._fauda(client)

        assert {entry["source_key"] for entry in card["availability"]} == {"netflix_il", "mako"}

    def test_a_card_shows_only_current_availability(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"q": "Foxtrot", "available": "any"}).json()

        assert body["items"][0]["availability"] == []


class TestTitleDetail:
    def test_returns_the_full_record(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get(f"/api/v1/titles/{catalog.fauda}").json()

        assert body["overview_he"] == "יחידה מסתערבת."
        assert body["seasons"] == 4

    def test_every_rating_is_attributed_and_linked(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """A score without its source is a rumour."""
        ratings = client.get(f"/api/v1/titles/{catalog.fauda}").json()["ratings"]

        by_provider = {rating["provider"]: rating for rating in ratings}
        assert by_provider["imdb"]["provider_name"] == "IMDb"
        assert by_provider["imdb"]["score_display"] == "8.3"
        assert by_provider["imdb"]["url"].startswith("https://www.imdb.com/")

    def test_percentage_providers_display_as_percentages(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        ratings = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()["ratings"]

        assert ratings[0]["score_display"] == "94%"

    def test_exposes_how_the_aggregate_was_computed(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get(f"/api/v1/titles/{catalog.fauda}").json()

        assert body["aggregate"]["score"] == 85
        assert "imdb" in body["aggregate"]["components"]

    def test_detail_includes_availability_that_lapsed(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """The page can say "was on Netflix until…" rather than staying silent."""
        entries = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()["availability"]

        assert len(entries) == 1
        assert entries[0]["is_current"] is False
        assert entries[0]["gone_since"] is not None

    def test_flags_a_source_no_longer_tracked(self, client: TestClient, catalog: Seeded) -> None:
        entries = client.get(f"/api/v1/titles/{catalog.shtisel}").json()["availability"]

        assert entries[0]["source_active"] is False

    def test_an_unknown_title_is_a_problem_document(self, client: TestClient) -> None:
        response = client.get("/api/v1/titles/999999")

        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/problem+json")


class TestSourcesAndGenres:
    def test_lists_every_source_including_retired_ones(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/sources").json()

        by_key = {source["key"]: source for source in body}
        assert by_key["free_tv"]["active"] is False
        assert by_key["free_tv"]["deactivated_at"] is not None

    def test_counts_what_each_source_currently_offers(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        by_key = {source["key"]: source for source in client.get("/api/v1/sources").json()}

        assert by_key["netflix_il"]["title_count"] == 1
        assert by_key["mako"]["title_count"] == 1

    def test_lists_genres(self, client: TestClient, catalog: Seeded) -> None:
        body = client.get("/api/v1/genres").json()

        assert {genre["name_en"] for genre in body} == {"Drama", "Comedy"}
        assert {genre["name_he"] for genre in body} == {"דרמה", "קומדיה"}


class TestRentalPrices:
    """A rent/buy offer carries what it costs; every other offer carries None.

    Seeded here rather than in the shared catalog: the corpus other tests count
    and sort must not shift because one source charges money.
    """

    def _rent(
        self,
        session_factory: sessionmaker[Session],
        catalog: Seeded,
        **overrides: object,
    ) -> None:
        with session_factory() as session:
            source = Source(
                key="cinematheque_vod",
                name="Cinematheque VOD (Tel Aviv)",
                kind=SourceKind.RENT_BUY,
                website_url="https://www.cinema.co.il/vod/",
            )
            session.add(source)
            session.flush()
            values: dict[str, object] = {
                "price_minor": 1990,
                "price_currency": "ILS",
                "deep_link_url": "https://cintlv.pres.global/order/132926",
            }
            values.update(overrides)
            session.add(
                Availability(
                    title_id=catalog.foxtrot,
                    source_id=source.id,
                    offer_type=OfferType.RENT,
                    **values,  # type: ignore[arg-type]
                )
            )
            session.commit()

    def _offer(self, client: TestClient, catalog: Seeded) -> dict:
        entries = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()["availability"]
        return next(entry for entry in entries if entry["source_key"] == "cinematheque_vod")

    def test_detail_exposes_the_price_with_its_currency(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        self._rent(session_factory, catalog)

        offer = self._offer(client, catalog)

        assert offer["offer_type"] == "rent"
        assert offer["price_minor"] == 1990
        assert offer["price_currency"] == "ILS"
        assert offer["deep_link_url"] == "https://cintlv.pres.global/order/132926"

    def test_an_offer_without_a_price_reports_none_not_zero(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Included in a subscription is not the same as costing nothing."""
        entries = client.get(f"/api/v1/titles/{catalog.fauda}").json()["availability"]

        assert all(entry["price_minor"] is None for entry in entries)
        assert all(entry["price_currency"] is None for entry in entries)


class TestCreditsAndPeople:
    """Who made a title, and one page per person per role.

    Seeded here rather than in the shared catalog: the corpus other tests count
    and sort must not shift because a film gained a director.
    """

    def _seed(self, session_factory: sessionmaker[Session], catalog: Seeded) -> tuple[int, int]:
        """Returns the (director, actor) ids, which are how they are addressed."""
        with session_factory() as session:
            director = Person(name_he="איילת מנחמי", name_en="Ayelet Menachemi")
            actor = Person(name_en="Lior Raz", tmdb_id=21)
            session.add_all([director, actor])
            session.flush()
            ids = (director.id, actor.id)
            session.add_all(
                [
                    Credit(
                        title_id=catalog.foxtrot,
                        person_id=director.id,
                        role=CreditRole.DIRECTOR,
                        source="israel_film_archive",
                    ),
                    Credit(
                        title_id=catalog.foxtrot,
                        person_id=actor.id,
                        role=CreditRole.CAST,
                        character="Doron",
                        billing_order=0,
                        source="tmdb",
                    ),
                    # The same person, a different hat, on another title.
                    Credit(
                        title_id=catalog.fauda,
                        person_id=director.id,
                        role=CreditRole.CAST,
                        character="Herself",
                        billing_order=1,
                        source="tmdb",
                    ),
                ]
            )
            session.commit()
        return ids

    def test_a_title_carries_its_credits_crew_first(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        director_id, actor_id = self._seed(session_factory, catalog)

        body = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()

        assert [(c["role"], c["person"]["id"]) for c in body["credits"]] == [
            ("director", director_id),
            ("cast", actor_id),
        ]
        assert body["credits"][1]["character"] == "Doron"

    def test_a_person_page_lists_their_whole_body_of_work(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """One page per person: someone who directs and acts is one human."""
        director_id, _ = self._seed(session_factory, catalog)

        body = client.get(f"/api/v1/people/{director_id}").json()

        assert body["name_he"] == "איילת מנחמי"
        assert [(c["role"], c["title"]["id"]) for c in body["credits"]] == [
            ("director", catalog.foxtrot),
            ("cast", catalog.fauda),
        ]

    def test_credits_lead_with_what_they_made(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """Director before cast, so a page opens on their work, not a bit part."""
        director_id, _ = self._seed(session_factory, catalog)

        roles = [c["role"] for c in client.get(f"/api/v1/people/{director_id}").json()["credits"]]

        assert roles == sorted(roles, key=["director", "cinematographer", "cast"].index)

    def test_a_cast_credit_says_who_they_played(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        _, actor_id = self._seed(session_factory, catalog)

        body = client.get(f"/api/v1/people/{actor_id}").json()

        assert [(c["role"], c["character"]) for c in body["credits"]] == [("cast", "Doron")]

    def test_an_unknown_person_is_a_404(self, client: TestClient, catalog: Seeded) -> None:
        response = client.get("/api/v1/people/999999")

        assert response.status_code == 404
        assert response.headers["content-type"].startswith("application/problem+json")

    def test_an_id_that_is_not_a_number_is_rejected(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        assert client.get("/api/v1/people/not-an-id").status_code == 422

    def test_one_source_wins_a_role_rather_than_naming_a_person_twice(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """The archive's Hebrew director and TMDB's Latin one are one human."""
        self._seed(session_factory, catalog)
        with session_factory() as session:
            canonical = Person(name_en="Ayelet Menachemi", tmdb_id=99)
            session.add(canonical)
            session.flush()
            session.add(
                Credit(
                    title_id=catalog.foxtrot,
                    person_id=canonical.id,
                    role=CreditRole.DIRECTOR,
                    source="tmdb",
                )
            )
            session.commit()
            canonical_id = canonical.id

        body = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()
        directors = [c for c in body["credits"] if c["role"] == "director"]

        assert [c["person"]["id"] for c in directors] == [canonical_id]

    def test_a_role_tmdb_says_nothing_about_keeps_the_scraped_credit(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """Most Israeli cinema has no TMDB credits at all; the archive is it."""
        director_id, _ = self._seed(session_factory, catalog)

        body = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()
        directors = [c for c in body["credits"] if c["role"] == "director"]

        assert [c["person"]["id"] for c in directors] == [director_id]

    def test_a_title_without_credits_reports_an_empty_list(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get(f"/api/v1/titles/{catalog.shtisel}").json()

        assert body["credits"] == []


class TestTitleMetadata:
    def test_language_and_countries_are_codes_the_client_can_localise(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            title = session.get(Title, catalog.foxtrot)
            assert title is not None
            title.original_language = "he"
            title.origin_countries = "IL,FR"
            session.commit()

        body = client.get(f"/api/v1/titles/{catalog.foxtrot}").json()

        assert body["original_language"] == "he"
        assert body["origin_countries"] == ["IL", "FR"]

    def test_a_title_with_no_country_reports_none_rather_than_a_blank(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get(f"/api/v1/titles/{catalog.fauda}").json()

        assert body["origin_countries"] == []
        assert body["original_language"] is None


class TestSuggest:
    """Search-as-you-type. People are here because nothing else could reach them."""

    def _people(self, session_factory: sessionmaker[Session], catalog: Seeded) -> None:
        with session_factory() as session:
            famous = Person(name_en="Gal Gadot")
            unknown = Person(name_en="Gal Gadot")  # a real hazard: names repeat
            session.add_all([famous, unknown, Person(name_he="לירז צ'רכי")])
            session.flush()
            for role in (CreditRole.CAST, CreditRole.DIRECTOR):
                session.add(
                    Credit(
                        title_id=catalog.fauda,
                        person_id=famous.id,
                        role=role,
                        source="tmdb",
                    )
                )
            session.commit()

    def test_a_title_is_offered_from_its_first_letters(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"q": "fau"}).json()
        suggested = client.get("/api/v1/suggest", params={"q": "fau"}).json()

        assert body["total"] >= 1
        assert "Fauda" in [item["name_en"] for item in suggested["titles"]]

    def test_a_suggestion_carries_its_score(self, client: TestClient, catalog: Seeded) -> None:
        """The dropdown shows the pill the cards show; it needs the number for it."""
        body = client.get("/api/v1/suggest", params={"q": "fau"}).json()

        assert [item["score"] for item in body["titles"] if item["id"] == catalog.fauda] == [85]

    def test_an_unrated_title_is_still_suggested(self, client: TestClient, catalog: Seeded) -> None:
        """Unrated is a score of its own, not a reason to drop a title."""
        body = client.get("/api/v1/suggest", params={"q": "שטיסל", "available": "any"}).json()

        assert [(item["id"], item["score"]) for item in body["titles"]] == [(catalog.shtisel, None)]

    def test_a_hebrew_prefix_finds_the_same_title(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """One index, two languages: the whole point of the bilingual catalog."""
        body = client.get("/api/v1/suggest", params={"q": "פאוד"}).json()

        assert "Fauda" in [item["name_en"] for item in body["titles"]]

    def test_a_suggestion_is_narrowed_the_way_the_grid_is(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """A suggestion is a preview of a result, so it takes the same filters.

        Offered without them, the list advertised titles the grid then said did
        not exist: "batman" with one service selected suggested seven of them
        over an empty catalog.
        """
        wide = client.get("/api/v1/suggest", params={"q": "fau"}).json()
        assert "Fauda" in [item["name_en"] for item in wide["titles"]]

        narrow = client.get(
            "/api/v1/suggest", params={"q": "fau", "sources": "no_such_service"}
        ).json()

        assert narrow["titles"] == []

    def test_the_two_agree_under_the_same_filter(self, client: TestClient, catalog: Seeded) -> None:
        """Whatever the filter, the dropdown cannot offer what the grid denies."""
        params = {"q": "fau", "sources": "no_such_service"}

        listed = client.get("/api/v1/titles", params=params).json()
        suggested = client.get("/api/v1/suggest", params=params).json()

        assert listed["total"] == 0
        assert suggested["titles"] == []

    def test_people_are_not_narrowed_by_a_service(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """A director is not on a streaming service; filtering them by one would
        answer a different question from the one being asked."""
        self._people(session_factory, catalog)

        body = client.get(
            "/api/v1/suggest", params={"q": "gal", "sources": "no_such_service"}
        ).json()

        assert body["people"]

    def test_people_can_be_found_at_all(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        self._people(session_factory, catalog)

        body = client.get("/api/v1/suggest", params={"q": "gal"}).json()

        assert body["people"][0]["name_en"] == "Gal Gadot"

    def test_the_one_with_the_work_comes_first(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """A hundred names in the catalog belong to more than one person."""
        self._people(session_factory, catalog)

        people = client.get("/api/v1/suggest", params={"q": "gadot"}).json()["people"]

        assert people[0]["credit_count"] == 2
        assert people[-1]["credit_count"] == 0

    def test_a_suggested_person_is_the_person_that_id_belongs_to(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """The ranking reads ids straight out of the search index.

        It can, because the index is external-content over ``people`` and its
        rowid is that table's id - and it must, because joining the table back
        in to re-derive an id it already had was a row read per match, and the
        whole of a dropdown that took 420ms on an ordinary two-letter query.

        This is what would break silently if that ever stopped being true: the
        list would still come back, still be ranked, and name the wrong people.
        """
        self._people(session_factory, catalog)

        suggested = client.get("/api/v1/suggest", params={"q": "gal"}).json()["people"][0]

        with session_factory() as session:
            stored = session.get(Person, suggested["id"])

        assert stored is not None
        assert (stored.name_en, stored.name_he) == (suggested["name_en"], suggested["name_he"])

    def test_the_query_comes_back_with_the_answer(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Keystrokes outrun round trips; a client has to be able to drop a stale reply."""
        body = client.get("/api/v1/suggest", params={"q": "fau"}).json()

        assert body["query"] == "fau"

    def test_an_overview_word_is_not_a_name(self, client: TestClient, catalog: Seeded) -> None:
        """Suggesting every film whose synopsis mentions a word is noise."""
        body = client.get("/api/v1/suggest", params={"q": "undercover"}).json()

        assert body["titles"] == []

    def test_nothing_matching_is_not_an_error(self, client: TestClient) -> None:
        response = client.get("/api/v1/suggest", params={"q": "zzzzqqq"})

        assert response.status_code == 200
        assert response.json()["titles"] == []

    def test_an_empty_query_is_rejected(self, client: TestClient) -> None:
        assert client.get("/api/v1/suggest", params={"q": ""}).status_code == 422


class TestSuggestHebrewPeople:
    """People are found by their Hebrew name, on any word, whatever the final letters."""

    def _seed(self, session_factory: sessionmaker[Session], catalog: Seeded) -> dict[str, int]:
        with session_factory() as session:
            quentin = Person(name_en="Quentin Tarantino", name_he="קוונטין טרנטינו")
            namesake = Person(name_en="Other Tarantino", name_he="אחר טרנטינו")
            franklin = Person(name_en="Ben Franklin", name_he="בן פרנקלין", aliases_he="בנימין")
            session.add_all([quentin, namesake, franklin])
            session.flush()
            for role in (CreditRole.CAST, CreditRole.DIRECTOR):
                session.add(
                    Credit(
                        title_id=catalog.fauda,
                        person_id=quentin.id,
                        role=role,
                        source="tmdb",
                    )
                )
            session.commit()
            return {"quentin": quentin.id, "namesake": namesake.id, "franklin": franklin.id}

    def _ids(self, client: TestClient, q: str) -> list[int]:
        body = client.get("/api/v1/suggest", params={"q": q}).json()
        return [person["id"] for person in body["people"]]

    def test_a_hebrew_surname_alone_finds_the_person(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        ids = self._seed(session_factory, catalog)

        found = self._ids(client, "טרנטינו")

        assert found[0] == ids["quentin"]
        assert ids["namesake"] in found

    def test_a_hebrew_full_name_finds_only_that_person(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        ids = self._seed(session_factory, catalog)

        assert self._ids(client, "קוונטין טרנטינו") == [ids["quentin"]]

    def test_the_hebrew_name_is_returned_for_display(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        self._seed(session_factory, catalog)

        people = client.get("/api/v1/suggest", params={"q": "טרנטינו"}).json()["people"]

        assert people[0]["name_he"] == "קוונטין טרנטינו"

    def test_the_most_credited_person_comes_first(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        ids = self._seed(session_factory, catalog)

        people = client.get("/api/v1/suggest", params={"q": "טרנטינו"}).json()["people"]

        assert [p["id"] for p in people][:2] == [ids["quentin"], ids["namesake"]]
        assert people[0]["credit_count"] == 2

    @pytest.mark.parametrize("typed", ["פרנקלין", "פרנקלינ", "בנ פרנקלינ"])
    def test_final_letter_forms_do_not_matter(
        self,
        client: TestClient,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
        typed: str,
    ) -> None:
        ids = self._seed(session_factory, catalog)

        assert self._ids(client, typed) == [ids["franklin"]]

    def test_final_letter_forms_in_the_middle_of_a_typed_prefix(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        ids = self._seed(session_factory, catalog)

        assert self._ids(client, "בנימי") == [ids["franklin"]]
        assert self._ids(client, "בנימינ") == [ids["franklin"]]

    def test_another_hebrew_spelling_finds_the_person(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        ids = self._seed(session_factory, catalog)

        assert self._ids(client, "בנימין") == [ids["franklin"]]

    def test_the_english_name_still_matches(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        ids = self._seed(session_factory, catalog)

        assert self._ids(client, "Tarantino")[0] == ids["quentin"]

    def test_a_person_written_in_the_database_after_the_fact_is_found(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """The folded column is kept by the model, not by whoever wrote the name."""
        ids = self._seed(session_factory, catalog)
        with session_factory() as session:
            person = session.get(Person, ids["franklin"])
            assert person is not None
            person.name_he = "בן פרנקלין השני"
            session.commit()

        assert self._ids(client, "השני") == [ids["franklin"]]

    def test_a_title_with_the_same_words_is_still_returned(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        self._seed(session_factory, catalog)

        body = client.get("/api/v1/suggest", params={"q": "פאודה"}).json()

        assert body["people"] == []
        assert body["titles"]


class TestRelevance:
    """A search asks a question; the closest match is the answer to it."""

    def test_searching_orders_by_match_rather_than_score(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """A well-rated title that merely mentions the word used to come first."""
        with session_factory() as session:
            session.add(
                Title(
                    type=TitleKind.SERIES,
                    name_en="Something Else",
                    overview_en="A fauda of noise and confusion.",
                )
            )
            session.commit()

        first = ids(client.get("/api/v1/titles", params={"q": "fauda", "available": "any"}).json())

        assert first[0] == catalog.fauda

    def test_an_explicit_sort_still_wins(self, client: TestClient, catalog: Seeded) -> None:
        """Choosing an order is choosing it; only silence means "you decide"."""
        body = client.get(
            "/api/v1/titles", params={"q": "a", "sort": "year", "available": "any"}
        ).json()
        by_year = client.get("/api/v1/titles", params={"sort": "year", "available": "any"}).json()

        assert ids(body) == [i for i in ids(by_year) if i in ids(body)]

    def test_relevance_without_anything_to_match_falls_back(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        """Nothing typed means nothing to rank against, so it means best rated."""
        asked = client.get("/api/v1/titles", params={"sort": "relevance", "available": "any"})
        scored = client.get("/api/v1/titles", params={"sort": "score", "available": "any"})

        assert asked.status_code == 200
        assert ids(asked.json()) == ids(scored.json())

    def test_browsing_still_leads_with_the_best_rated(
        self, client: TestClient, catalog: Seeded
    ) -> None:
        body = client.get("/api/v1/titles", params={"available": "any"}).json()

        assert ids(body)[0] == catalog.foxtrot


class TestRememberingTheTotal:
    """Counting every match is about half the cost of a titles request.

    38,812 rows for the default view on the deployed catalog, 153ms of the
    ~315ms the request takes - for a number that is the same all day. It is
    remembered for a minute, which is what these pin: cheap when the filters
    repeat, never shared between filters that mean different things.
    """

    def test_the_count_is_not_run_again_for_the_same_filters(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        counted = _count_counts(session_factory)
        for _ in range(5):
            client.get("/api/v1/titles", params={"available": "any"})

        assert counted() == 1

    def test_different_filters_get_their_own_count(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """A total belongs to the filters that produced it, or the grid says
        there are three pages of something there is one page of."""
        counted = _count_counts(session_factory)
        client.get("/api/v1/titles", params={"available": "any"})
        client.get("/api/v1/titles", params={"available": "any", "type": "movie"})

        assert counted() == 2

    def test_paging_reuses_the_count_rather_than_redoing_it(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        """Page two matches the same rows as page one; only the slice differs."""
        counted = _count_counts(session_factory)
        client.get("/api/v1/titles", params={"available": "any", "page_size": 1})
        client.get("/api/v1/titles", params={"available": "any", "page_size": 1, "page": 2})

        assert counted() == 1

    def test_the_totals_are_still_right(self, client: TestClient, catalog: Seeded) -> None:
        """The cheap answer has to be the same answer."""
        everything = client.get("/api/v1/titles", params={"available": "any"}).json()
        films = client.get("/api/v1/titles", params={"available": "any", "type": "movie"}).json()

        assert everything["total"] == 3
        assert films["total"] == len(
            [item for item in everything["items"] if item["type"] == "movie"]
        )

    def test_a_total_past_its_minute_is_counted_again(
        self,
        client: TestClient,
        catalog: Seeded,
        session_factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Remembered, but not for ever - otherwise a sync's new titles would
        never show up in the page count."""
        monkeypatch.setattr(catalog_router, "COUNT_TTL", dt.timedelta(seconds=-1))
        counted = _count_counts(session_factory)
        for _ in range(3):
            client.get("/api/v1/titles", params={"available": "any"})

        assert counted() == 3

    def test_a_new_title_reaches_the_total_once_the_minute_is_up(
        self, client: TestClient, catalog: Seeded, session_factory: sessionmaker[Session]
    ) -> None:
        before = client.get("/api/v1/titles", params={"available": "any"}).json()["total"]
        with session_factory() as session:
            title = Title(type=TitleKind.MOVIE, name_en="Something New", year=2026)
            session.add(title)
            session.flush()
            # A title reaches the catalog by being offered somewhere; one with
            # no availability at all is not in it and should not be counted.
            session.add(
                Availability(
                    title_id=title.id,
                    source_id=catalog.netflix,
                    offer_type=OfferType.STREAM,
                    first_seen=NOW,
                    last_seen=NOW,
                )
            )
            session.commit()

        catalog_router.forget_totals()
        after = client.get("/api/v1/titles", params={"available": "any"}).json()["total"]

        assert after == before + 1

    def test_what_is_remembered_cannot_grow_without_bound(
        self, client: TestClient, catalog: Seeded, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A crawler trying every filter combination must not be able to fill
        memory with page totals."""
        monkeypatch.setattr(catalog_router, "COUNT_CACHE_SIZE", 4)
        for year in range(1990, 2000):
            client.get("/api/v1/titles", params={"available": "any", "year_min": year})

        assert len(catalog_router._counts) <= 4


def _count_counts(factory: sessionmaker[Session]) -> Any:
    """Counts SELECT count(*) statements issued from here on."""
    seen = 0

    def before(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        nonlocal seen
        if "count(*)" in statement.lower():
            seen += 1

    bind = factory.kw["bind"]
    event.listen(bind, "before_cursor_execute", before)
    return lambda: seen
