"""``compact_result``: a tool result shrunk for a slow model, never cut mid-JSON."""

from __future__ import annotations

import json
from typing import Any

from eifo_api.chat.compact import compact_result


def _entries(prefix: str, n: int, *, ids: bool) -> list[dict[str, Any]]:
    return [
        {
            "name": f"{prefix} {i}",
            **({"id": 100 + i} if ids else {}),
            "titles": 5 + i,
            "average": 7.5 + i / 10,
        }
        for i in range(n)
    ]


def _taste() -> str:
    body = {
        "rated": 212,
        "average_rating": 6.9,
        "vs_critics": "kinder",
        "favourites": [
            {"id": i, "name": f"Favourite film number {i}", "year": 2000 + i, "my_rating": 10}
            for i in range(1, 11)
        ],
        "dislikes": [
            {"id": 50 + i, "name": f"Disliked film {i}", "year": 1990 + i, "my_rating": 2}
            for i in range(1, 6)
        ],
        "likes": {
            "genres": _entries("Genre", 10, ids=False),
            "directors": _entries("Director", 10, ids=True),
            "cast": _entries("Actor", 10, ids=True),
        },
        "dislikes_by": {"genres": _entries("Bad genre", 8, ids=False)},
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def test_a_big_taste_profile_fits_the_budget_and_stays_json() -> None:
    text = _taste()
    assert len(text) > 3000
    small = compact_result("taste_profile", text, 800)
    assert len(small) <= 800
    data = json.loads(small)
    assert data["rated"] == 212
    assert data["vs_critics"] == "kinder"
    assert data["favourites"][0] == {"id": 1, "name": "Favourite film number 1"}
    director = data["likes"]["directors"][0]
    assert director == {"name": "Director 0", "id": 100, "average": 7.5}


def test_a_listing_keeps_id_name_year_and_score() -> None:
    items = [
        {"id": i, "name": f"Title {i}", "year": 2000 + i, "score": 7.1, "overview": "x" * 200}
        for i in range(10)
    ]
    text = json.dumps({"total": 240, "results": items})
    small = compact_result("search_titles", text, 500)
    data = json.loads(small)
    assert len(small) <= 500
    assert data["total"] == 240
    assert data["results"][0] == {"id": 0, "name": "Title 0", "year": 2000, "score": 7.1}
    assert "overview" not in data["results"][0]


def test_a_listing_drops_trailing_items_and_says_so() -> None:
    items = [{"id": i, "name": f"Title {i}", "year": 2000, "score": 7.1} for i in range(40)]
    data = json.loads(compact_result("search_titles", json.dumps({"results": items}), 300))
    assert 0 < len(data["results"]) < 40
    assert data["truncated"] == 40 - len(data["results"])
    assert data["results"][0]["id"] == 0


def test_under_budget_and_unlimited_are_unchanged() -> None:
    text = _taste()
    assert compact_result("taste_profile", text, 0) == text
    assert compact_result("taste_profile", text, len(text)) == text


def test_text_that_is_not_a_json_object_is_unchanged() -> None:
    assert compact_result("find", "The find tool failed. " * 50, 100).startswith("The find")
    assert compact_result("find", "[1,2,3]" * 100, 10) == "[1,2,3]" * 100


def test_an_unknown_shape_is_halved_and_stays_json() -> None:
    text = json.dumps({"things": [{"v": "x" * 20} for _ in range(50)]})
    small = compact_result("my_lists", text, 200)
    assert len(small) <= 200
    assert 0 < len(json.loads(small)["things"]) < 50


def test_the_last_resort_is_a_small_valid_object() -> None:
    text = json.dumps({"blob": "x" * 5000})
    small = compact_result("get_title", text, 100)
    assert len(small) <= 200
    assert json.loads(small)["tool"] == "get_title"
