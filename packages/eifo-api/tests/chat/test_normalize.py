"""A genre typed as free text moves to ``genres``; a near miss gets a chip."""

from __future__ import annotations

from typing import Any

import pytest

from eifo_api.chat.normalize import genre_from_query, genre_in_query
from eifo_api.chat.wording import refine_chips


class TestGenreFromQuery:
    @pytest.mark.parametrize(
        ("query", "genre"),
        [
            ("drama", "Drama"),
            ("דרמה", "Drama"),
            ("Comedy", "Comedy"),
            ("קומדיה", "Comedy"),
            ("sci-fi", "Science Fiction"),
            ("  Drama ", "Drama"),
        ],
    )
    def test_an_exact_genre_name_moves_to_genres(self, query: str, genre: str) -> None:
        args, note = genre_from_query("search_titles", {"query": query, "services": ["Netflix"]})

        assert args == {"services": ["Netflix"], "genres": [genre]}
        assert note is not None
        assert "genres" in note

    def test_a_title_stays_a_query(self) -> None:
        args = {"query": "Total Drama"}
        assert genre_from_query("search_titles", args) == (args, None)

    def test_type_is_untouched(self) -> None:
        args, _ = genre_from_query("search_titles", {"query": "drama"})
        assert "type" not in args

    def test_an_existing_genre_is_kept_and_not_doubled(self) -> None:
        args, _ = genre_from_query("search_titles", {"query": "drama", "genres": ["Comedy"]})
        assert args["genres"] == ["Comedy", "Drama"]
        again, _ = genre_from_query("search_titles", {"query": "דרמה", "genres": ["Drama"]})
        assert again["genres"] == ["Drama"]
        assert "query" not in again

    def test_the_input_is_not_changed(self) -> None:
        original: dict[str, Any] = {"query": "drama"}
        genre_from_query("search_titles", original)
        assert original == {"query": "drama"}

    def test_other_tools_are_left_alone(self) -> None:
        args = {"query": "drama"}
        assert genre_from_query("find", args) == (args, None)


class TestGenreInQuery:
    def test_a_genre_among_words(self) -> None:
        assert genre_in_query("search_titles", {"query": "Total Drama"}) == "Drama"
        assert genre_in_query("search_titles", {"query": "סרט קומדיה"}) == "Comedy"
        assert genre_in_query("search_titles", {"query": "science fiction films"}) == (
            "Science Fiction"
        )

    @pytest.mark.parametrize("query", ["drama", "Fauda", "dramatic", "", None])
    def test_none_for_an_exact_genre_or_no_genre(self, query: str | None) -> None:
        assert genre_in_query("search_titles", {"query": query}) is None

    def test_the_chip_reruns_with_the_genre_and_no_query(self) -> None:
        args = {"query": "Total Drama", "services": ["Netflix"]}
        chips = refine_chips("search_titles", args, "en")
        chip = next(c for c in chips if c["label"] == "Drama as a genre")
        assert chip["args"] == {"services": ["Netflix"], "genres": ["Drama"]}
        he = refine_chips("search_titles", args, "he")
        assert he[0]["label"] == "Drama כז'אנר"

    def test_no_chip_without_a_near_miss(self) -> None:
        chips = refine_chips("search_titles", {"query": "Fauda"}, "en")
        assert all("as a genre" not in c["label"] for c in chips)
