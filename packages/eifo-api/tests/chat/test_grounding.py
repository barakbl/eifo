"""Plain text, grounded titles, the 700-character cut."""

from __future__ import annotations

from eifo_api.chat.grounding import MAX_TEXT_CHARS, cut, ground, plain

NAMES = {1: "Fauda", 2: "Foxtrot", 3: "שטיסל"}


class TestPlain:
    def test_markdown_code_and_links_are_removed(self) -> None:
        raw = "# Title\n- **bold** and _kept_ `code`\n[the site](https://x.example/a) www.y.example"
        assert plain(raw) == "Title bold and _kept_ code the site"

    def test_a_fenced_block_goes_entirely(self) -> None:
        assert plain("before\n```py\nprint(1)\n```\nafter") == "before after"

    def test_an_unclosed_fence_goes_too(self) -> None:
        assert plain("hello ```never closed") == "hello"

    def test_id_markers_survive(self) -> None:
        assert plain("see [[12]]") == "see [[12]]"

    def test_whitespace_is_collapsed(self) -> None:
        assert plain("a \t b\n\n\n c") == "a b c"


class TestCut:
    def test_short_text_is_untouched(self) -> None:
        assert cut("short") == "short"

    def test_long_text_is_cut_at_a_word_with_an_ellipsis(self) -> None:
        out = cut("word " * 400)
        assert len(out) <= MAX_TEXT_CHARS
        assert out.endswith("word…")

    def test_no_space_to_cut_at(self) -> None:
        out = cut("x" * 1000, 50)
        assert len(out) == 50
        assert out.endswith("…")


class TestGround:
    def test_a_returned_id_becomes_its_name_and_a_link(self) -> None:
        text, links = ground("Start with [[1]], then [[2]].", {1, 2}, NAMES)
        assert text == "Start with Fauda, then Foxtrot."
        assert [(link.id, text[link.start : link.end]) for link in links] == [
            (1, "Fauda"),
            (2, "Foxtrot"),
        ]

    def test_an_id_no_tool_returned_is_dropped_to_plain_text(self) -> None:
        text, links = ground("Try [[1]] or [[2]] tonight", {1}, NAMES)
        assert text == "Try Fauda or tonight"
        assert [link.id for link in links] == [1]

    def test_a_known_id_without_a_name_is_not_linked(self) -> None:
        text, links = ground("See [[9]].", {9}, NAMES)
        assert (text, links) == ("See.", [])

    def test_hebrew_names_link_too(self) -> None:
        text, links = ground("אולי [[3]] הערב", {3}, NAMES)
        assert text == "אולי שטיסל הערב"
        assert text[links[0].start : links[0].end] == "שטיסל"

    def test_links_past_the_cut_are_dropped(self) -> None:
        text, links = ground("word " * 200 + "[[1]]", {1}, NAMES)
        assert len(text) <= MAX_TEXT_CHARS
        assert links == []

    def test_no_markdown_or_urls_survive_whatever_the_model_wrote(self) -> None:
        text, _ = ground("**[[1]]** see https://evil.example `x`", {1}, NAMES)
        assert text == "Fauda see x"
