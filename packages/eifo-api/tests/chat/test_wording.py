"""The server-written heading, why line, pills, chips and catalog link."""

from __future__ import annotations

from typing import Any

import pytest

from eifo_api.chat.wording import (
    WhyFacts,
    catalog_href,
    heading,
    normalise_lang,
    pills,
    refine_chips,
    status_label,
    why,
)

Args = dict[str, Any]


@pytest.mark.parametrize(
    ("tool", "args", "en", "he"),
    [
        (
            "search_titles",
            {"genres": ["Comedy"], "services": ["mine"], "max_minutes": 120},
            "Comedies on your services, under two hours",
            "קומדיות בשירותים שלך, עד שעתיים",
        ),
        (
            "search_titles",
            {"genres": ["Drama"], "type": "series", "services": ["Netflix"], "min_score": 75},
            "Drama series on Netflix, scored 75+",
            "סדרות דרמה ב-Netflix, בציון 75+",
        ),
        (
            "search_titles",
            {"type": "movie", "year_from": 1990, "year_to": 1999, "max_minutes": 90},
            "Movies, under 90 minutes, from 1990 to 1999",
            "סרטים, עד 90 דקות, מ-1990 עד 1999",
        ),
        ("search_titles", {}, "Titles", "כותרים"),
        (
            "search_titles",
            {"genres": ["Polka"], "skip": "listed"},
            "Polka titles, you haven't seen",
            "כותרים מסוג Polka, שעוד לא ראית",
        ),
        (
            "search_titles",
            {"query": "heist"},
            "Titles, matching “heist”",
            "כותרים, התואמים “heist”",
        ),
        (
            "search_titles",
            {"genres": ["Thriller", "Comedy"], "type": "movie"},
            "Thriller and Comedy movies",
            "סרטים מתח וקומדיה",
        ),
        ("recommendations", {}, "Picks for you", "המלצות בשבילך"),
        (
            "recommendations",
            {"genres": ["Comedy"], "max_minutes": 100},
            "Comedies, picked for you, under 100 minutes",
            "קומדיות, נבחרו בשבילך, עד 100 דקות",
        ),
        ("whats_new", {"services": ["mine"]}, "New arrivals on your services", "חדש בשירותים שלך"),
        ("whats_new", {}, "New arrivals", "חדש"),
    ],
)
def test_heading_in_both_languages(tool: str, args: Args, en: str, he: str) -> None:
    assert heading(tool, args, "en") == en
    assert heading(tool, args, "he") == he


def test_similar_to_names_its_starting_title() -> None:
    assert heading("similar_to", {"title_id": 7}, "en", seed_title="Fauda") == "Titles like Fauda"
    assert heading("similar_to", {"title_id": 7}, "he", seed_title="פאודה") == "כותרים דומים לפאודה"
    assert heading("similar_to", {"title_id": 7}, "en") == "Titles like that title"


def test_a_person_is_named_when_known() -> None:
    args = {"person_id": 5, "person_role": "director"}
    assert heading("search_titles", args, "en", person="Ari Folman") == (
        "Titles, directed by Ari Folman"
    )
    assert heading("search_titles", {"person_id": 5}, "he", person="ג'ורג'") == "כותרים, עם ג'ורג'"


@pytest.mark.parametrize(
    ("minutes", "en", "he"),
    [
        (60, "under an hour", "עד שעה"),
        (180, "under three hours", "עד שלוש שעות"),
        (240, "under 4 hours", "עד 4 שעות"),
        (95, "under 95 minutes", "עד 95 דקות"),
    ],
)
def test_runtime_phrases(minutes: int, en: str, he: str) -> None:
    args = {"max_minutes": minutes}
    assert heading("search_titles", args, "en").endswith(en)
    assert heading("search_titles", args, "he").endswith(he)


class TestWhy:
    def test_similar_to_names_the_title_it_started_from(self) -> None:
        facts = WhyFacts(seed_title="Fauda")
        assert why("similar_to", {}, "en", facts) == "Because you asked for titles like Fauda."
        assert why("similar_to", {}, "he", facts) == "כי ביקשת כותרים כמו Fauda."

    def test_a_recommendation_names_the_favourite_it_came_from(self) -> None:
        facts = WhyFacts(favourite="Veep", favourite_rating=9)
        assert why("recommendations", {}, "en", facts) == "Because you rated Veep 9/10."
        assert why("recommendations", {}, "he", facts) == "כי דירגת את Veep 9/10."
        unrated = WhyFacts(favourite="Veep")
        assert why("recommendations", {}, "en", unrated) == "Picked from your favourite, Veep."

    def test_a_director_or_lead_the_member_rated_highly(self) -> None:
        director = WhyFacts(liked_person="Ari Folman", liked_role="director")
        lead = WhyFacts(liked_person="Lior Raz", liked_role="lead")
        assert why("search_titles", {}, "en", director) == (
            "Includes a director you rated highly: Ari Folman."
        )
        assert why("search_titles", {}, "en", lead) == (
            "Includes a lead you rated highly: Lior Raz."
        )
        assert why("search_titles", {}, "he", director) == "יש כאן במאי שדירגת גבוה: Ari Folman."
        assert why("search_titles", {}, "he", lead) == "יש כאן שחקן ראשי שדירגת גבוה: Lior Raz."

    def test_the_best_scored_of_a_genre_on_a_service(self) -> None:
        args = {"genres": ["Comedy"], "services": ["Netflix"]}
        assert why("search_titles", args, "en") == ("The best-scored comedy on Netflix this month.")
        assert why("search_titles", args, "he") == "קומדיות עם הציון הגבוה ביותר ב-Netflix החודש."

    def test_precedence_seed_then_favourite_then_person_then_best(self) -> None:
        everything = WhyFacts(
            seed_title="A",
            favourite="B",
            favourite_rating=8,
            liked_person="C",
            liked_role="director",
        )
        args = {"genres": ["Comedy"], "services": ["Netflix"]}
        assert why("similar_to", args, "en", everything) == ("Because you asked for titles like A.")
        assert why("recommendations", args, "en", everything) == "Because you rated B 8/10."
        assert why("search_titles", args, "en", everything) == (
            "Includes a director you rated highly: C."
        )
        assert why("search_titles", args, "en") == "The best-scored comedy on Netflix this month."

    def test_nothing_to_say_is_none(self) -> None:
        assert why("search_titles", {}, "en") is None
        assert why("search_titles", {"genres": ["Comedy"]}, "en") is None  # no service named
        assert (
            why("search_titles", {"genres": ["Comedy"], "services": ["mine"], "sort": "year"}, "en")
            is None
        )
        assert why("whats_new", {}, "en") is None


class TestPillsAndChips:
    def test_one_pill_per_narrowing_argument(self) -> None:
        args = {
            "services": ["mine", "Netflix"],
            "type": "movie",
            "genres": ["Comedy"],
            "max_minutes": 120,
            "min_score": 70,
            "skip": "listed",
            "availability": "any",
        }
        got = pills("search_titles", args, "en")
        assert [(p["kind"], p["label"]) for p in got] == [
            ("services", "Your services"),
            ("services", "Netflix"),
            ("type", "Movies"),
            ("genre", "Comedy"),
            ("runtime", "under two hours"),
            ("score", "Score 70+"),
            ("skip", "Unseen"),
            ("availability", "Any availability"),
        ]
        assert [p["label"] for p in pills("search_titles", args, "he")][:5] == [
            "השירותים שלך",
            "Netflix",
            "סרטים",
            "קומדיה",
            "עד שעתיים",
        ]

    def test_defaults_make_no_pills(self) -> None:
        assert pills("search_titles", {"availability": "now", "skip": "none"}, "en") == []

    def test_chips_are_argument_edits(self) -> None:
        args = {"genres": ["Comedy"], "services": ["mine"], "max_minutes": 120, "min_score": 60}
        chips = {c["label"]: c["args"] for c in refine_chips("search_titles", args, "en")}
        assert chips["Shorter"]["max_minutes"] == 90
        assert chips["Higher score"]["min_score"] == 70
        assert "services" not in chips["Any service"]
        assert chips["Only unseen"]["skip"] == "listed"
        assert len(refine_chips("search_titles", args, "en")) <= 5

    def test_a_type_chip_offers_movies_only_then_any_type(self) -> None:
        only = {c["label"]: c["args"] for c in refine_chips("search_titles", {}, "en")}
        assert only["Only movies"] == {"type": "movie"}
        back = {
            c["label"]: c["args"] for c in refine_chips("search_titles", {"type": "movie"}, "en")
        }
        assert "Only movies" not in back
        assert "type" not in back["Any type"]
        he = [c["label"] for c in refine_chips("search_titles", {}, "he")]
        assert "רק סרטים" in he
        assert all(c["label"] != "Only movies" for c in refine_chips("whats_new", {}, "en"))

    def test_chips_in_hebrew_and_for_tools_with_fewer_arguments(self) -> None:
        assert [c["label"] for c in refine_chips("whats_new", {"services": ["mine"]}, "he")] == [
            "בכל שירות"
        ]
        assert refine_chips("whats_new", {}, "en") == []
        similar = refine_chips("similar_to", {"title_id": 1}, "en")
        assert all("genres" not in c["args"] for c in similar)
        assert all(c["args"]["title_id"] == 1 for c in similar)


class TestCatalogHref:
    def test_search_filters_map_to_the_web_query_keys(self) -> None:
        args = {
            "query": "heist",
            "services": ["netflix_il"],
            "type": "movie",
            "genres": ["Comedy", "Drama"],
            "year_from": 1990,
            "year_to": 1999,
            "min_score": 70,
            "max_minutes": 120,
            "availability": "any",
            "sort": "score",
        }
        href = catalog_href("search_titles", args, lambda names: [35, 18])
        assert href == (
            "/#/?q=heist&sources=netflix_il&type=movie&available=any&sort=score"
            "&year_min=1990&year_max=1999&genres=35,18&score_min=70&runtime_max=120"
        )

    def test_mine_leaves_sources_out_so_the_page_uses_the_members_own(self) -> None:
        assert catalog_href("search_titles", {"services": ["mine"]}) == "/#/"

    def test_unknown_genres_are_left_out(self) -> None:
        assert catalog_href("search_titles", {"genres": ["Polka"]}, lambda names: []) == "/#/"

    def test_tools_without_a_catalog_equivalent_have_no_link(self) -> None:
        assert catalog_href("similar_to", {"title_id": 3}) is None
        assert catalog_href("recommendations", {}) is None


def test_language_from_a_tag_or_header() -> None:
    assert normalise_lang("he-IL,he;q=0.9") == "he"
    assert normalise_lang("iw") == "he"
    assert normalise_lang("en-US") == "en"
    assert normalise_lang(None) == "en"
    assert normalise_lang("fr") == "en"


def test_status_label_falls_back_to_search() -> None:
    assert status_label("find", "en") == "Looking up a name"
    assert status_label("nope", "he") == "מחפש בקטלוג"


def test_hebrew_latin_names_are_hyphenated_and_services_joined() -> None:
    assert (
        heading("similar_to", {"title_id": 7}, "he", seed_title="Fauda") == "כותרים דומים ל-Fauda"
    )
    got = heading("search_titles", {"services": ["Netflix", "Disney+"]}, "he")
    assert "ב-Netflix וב-Disney+" in got


class TestNoticeText:
    def test_local_default_says_nothing_leaves_the_server(self) -> None:
        from eifo_api.chat.wording import notice_text
        from eifo_core.settings import ChatProfile

        assert "not sent to any outside company" in notice_text(ChatProfile(), "en")
        assert "30" in notice_text(ChatProfile(), "he")

    def test_provider_is_named_and_own_text_wins(self) -> None:
        from eifo_api.chat.wording import notice_text
        from eifo_core.settings import ChatProfile

        paid = ChatProfile(provider="Anthropic")
        assert "Anthropic" in notice_text(paid, "he")
        assert notice_text(ChatProfile(notice_he=" שלום "), "he") == "שלום"


class TestNotFoundNotice:
    def test_names_the_query_in_both_languages(self) -> None:
        from eifo_api.chat.wording import not_found_notice

        assert (
            not_found_notice("he", "טרנטינו") == "לא מצאתי את 'טרנטינו' בקטלוג. נסו את השם באנגלית."
        )
        assert not_found_notice("en", "Tarantino") == (
            "I didn't find 'Tarantino' in the catalog. Try the name in English."
        )

    def test_flattens_cuts_and_unlinks_the_query(self) -> None:
        from eifo_api.chat.wording import not_found_notice

        text = not_found_notice("en", "a\n[[12]]" + "x" * 200)
        assert "\n" not in text
        assert "[[" not in text
        assert len(text) < 140
