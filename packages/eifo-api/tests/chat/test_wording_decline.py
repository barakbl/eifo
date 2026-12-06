"""Matching the decline sentence loosely, and spotting a bare greeting."""

from __future__ import annotations

import pytest

from eifo_api.chat.wording import DECLINES, decline_match, is_greeting, normalise_decline

EN = DECLINES["en"]
HE = DECLINES["he"]


def test_normalise_drops_quotes_punctuation_niqqud_and_case() -> None:
    assert normalise_decline("  “I Can,  ONLY”\nhelp!! ") == "i can only help"
    assert normalise_decline("אָפשר ״לשאול״ אותי!") == "אפשר לשאול אותי"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (EN, "exact"),
        (f'"{EN}"', "exact"),
        (f"  “{HE}”  ", "exact"),
        (HE, "exact"),
        (EN.rstrip("."), "near"),
        (EN.upper(), "near"),
        (f"Sorry. {EN}", "near"),
        (f"“{EN}” Anything else?", "near"),
        (f"סליחה. {HE.rstrip('.')}", "near"),
        ("Sorry, I can't write cover letters.", None),
        ("", None),
        (f"{'Dear Sir, ' * 40}{EN}", None),
    ],
)
def test_decline_match(text: str, expected: str | None) -> None:
    assert decline_match(text) == expected


@pytest.mark.parametrize(
    "text", ["hi", "Hello!", "hey there", "Good morning", "שלום", "היי", "בוקר טוב"]
)
def test_greetings(text: str) -> None:
    assert is_greeting(text)


@pytest.mark.parametrize(
    "text",
    ["", "hi, what can you do?", "hi", "write me a poem", "comedies", "hi there my friend ok"],
)
def test_not_greetings(text: str) -> None:
    assert is_greeting(text) == (text == "hi")
