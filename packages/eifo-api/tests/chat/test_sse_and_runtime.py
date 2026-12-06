"""SSE framing and keep-alive, the runtime's health check and the warm-up."""

from __future__ import annotations

import asyncio
import datetime as dt
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from turn_fakes import PREFIX, ProbedModel, StubTools, make_profile

from eifo_api.app import create_app
from eifo_api.chat.context import compact_results, context_line, history_messages
from eifo_api.chat.messages import AssistantText, UserText
from eifo_api.chat.models.base import ModelRequest
from eifo_api.chat.models.fake import FakeChatModel
from eifo_api.chat.runtime import HEALTH_TTL_SECONDS, ChatRuntime
from eifo_api.chat.sse import KEEPALIVE_FRAME, encode, with_keepalive
from eifo_api.chat.turn import Done, Text
from eifo_core.models import ChatTurn


def test_a_frame_has_an_event_name_and_one_line_of_json() -> None:
    frame = encode(Text("שלום\nworld", "heading"))
    assert frame.startswith("event: text\ndata: ")
    assert frame.endswith("\n\n")
    assert frame.count("\n") == 3  # the newline in the text is escaped, not framed
    assert "שלום" in frame  # not \u-escaped
    assert encode(Done("listed", 4, 12)) == (
        'event: done\ndata: {"outcome":"listed","turn_id":4,"ms":12}\n\n'
    )
    assert KEEPALIVE_FRAME.startswith(":")


class TestKeepalive:
    def test_a_quiet_stretch_yields_none_and_loses_nothing(self) -> None:
        async def slow() -> AsyncIterator[str]:
            await asyncio.sleep(0.12)
            yield "a"
            yield "b"

        async def go() -> list[str | None]:
            return [item async for item in with_keepalive(slow(), 0.03)]

        got = asyncio.run(go())

        assert got[-2:] == ["a", "b"]
        assert got.count(None) >= 2
        assert all(item is None for item in got[:-2])

    def test_leaving_early_closes_the_source(self) -> None:
        closed: list[bool] = []

        async def forever() -> AsyncIterator[int]:
            try:
                while True:
                    await asyncio.sleep(10)
                    yield 1
            finally:
                closed.append(True)

        async def go() -> None:
            stream = with_keepalive(forever(), 0.01)
            assert await anext(stream) is None
            await stream.aclose()

        asyncio.run(go())

        assert closed == [True]

    def test_a_source_error_reaches_the_reader(self) -> None:
        async def broken() -> AsyncIterator[int]:
            yield 1
            raise ValueError("boom")

        async def go() -> list[int | None]:
            return [item async for item in with_keepalive(broken(), 1)]

        try:
            asyncio.run(go())
        except ValueError as error:
            assert str(error) == "boom"
        else:  # pragma: no cover
            raise AssertionError("the error was swallowed")


class TestRuntime:
    def test_health_is_asked_once_per_ttl(self, app: FastAPI) -> None:
        now = {"t": 100.0}
        model = ProbedModel([True, False])
        runtime = ChatRuntime(app, model_factory=lambda p: model, clock=lambda: now["t"])
        profile = _profile()

        async def go() -> list[bool]:
            first = await runtime.available(profile)
            again = await runtime.available(profile)  # remembered
            now["t"] += HEALTH_TTL_SECONDS + 1
            later = await runtime.available(profile)
            return [first, again, later]

        assert asyncio.run(go()) == [True, True, False]
        assert model.asked == 2

    def test_a_model_without_a_probe_counts_as_up(self, app: FastAPI) -> None:
        runtime = ChatRuntime(app, model_factory=lambda p: FakeChatModel([]))
        assert asyncio.run(runtime.available(_profile())) is True

    def test_a_model_that_cannot_be_built_is_down(self, app: FastAPI) -> None:
        def broken(profile: Any) -> Any:
            raise RuntimeError("no sdk")

        runtime = ChatRuntime(app, model_factory=broken)
        assert asyncio.run(runtime.available(_profile())) is False

    def test_warm_up_waits_for_a_healthy_runtime_then_warms_once(self, app: FastAPI) -> None:
        model = ProbedModel([False, False, True])
        runtime = ChatRuntime(app, model_factory=lambda p: model, tools=StubTools())
        waits: list[float] = []

        async def nap(seconds: float) -> None:
            waits.append(seconds)

        asyncio.run(runtime.warm_up(_profile(), sleep=nap))

        assert waits == [2.0, 4.0]
        assert len(model.warmed) == 1
        assert model.warmed[0].system == PREFIX
        assert model.warmed[0].messages == ()
        assert model.warmed[0].tools  # the same tools as a real turn, so the prefix matches

    def test_a_failing_warm_is_retried_not_fatal(self, app: FastAPI) -> None:
        model = ProbedModel([True, True])
        attempts: list[int] = []
        real = model.warm

        async def flaky(prefix: ModelRequest) -> None:
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("cold")
            await real(prefix)

        model.warm = flaky  # type: ignore[method-assign]
        runtime = ChatRuntime(app, model_factory=lambda p: model, tools=StubTools())

        async def nap(seconds: float) -> None:
            return None

        asyncio.run(runtime.warm_up(_profile(), sleep=nap))

        assert len(attempts) == 2
        assert len(model.warmed) == 1

    def test_startup_warms_a_configured_local_runtime(self, settings: Any, tmp_path: Any) -> None:
        settings.chat.profiles["local"].base_url = "http://127.0.0.1:9/v1"
        app = create_app(settings)
        model = ProbedModel([True])
        app.state.chat_runtime = ChatRuntime(app, model_factory=lambda p: model, tools=StubTools())
        try:
            with TestClient(app):
                for _ in range(100):
                    if model.warmed:
                        break
                    time.sleep(0.02)
        finally:
            app.state.engine.dispose()

        assert len(model.warmed) == 1

    def test_startup_without_a_runtime_url_starts_no_warm_up(self, app: FastAPI) -> None:
        model = ProbedModel([True])
        app.state.settings.chat.profiles["local"].base_url = ""
        app.state.chat_runtime = ChatRuntime(app, model_factory=lambda p: model)
        with TestClient(app):
            pass
        assert model.asked == 0
        assert model.warmed == []


class TestContext:
    def test_the_context_line(self) -> None:
        today = dt.date(2026, 12, 5)
        assert context_line(today, "he", ["Netflix", "yes"]) == (
            "[Today: 2026-12-05. UI language: he. Saved services: Netflix, yes.]"
        )
        assert context_line(today, "en", []).endswith("Saved services: none.]")

    def test_compaction_never_looks_like_a_mention(self) -> None:
        text = compact_results([1, 2, 3], {1: ("Fauda", 2015), 2: ("שטיסל", None)})
        assert text == '[1, "Fauda", 2015]; [2, "שטיסל", null]; [3, "", null]'
        assert "[[" not in text

    def test_only_the_last_turns_and_nothing_empty(self) -> None:
        turns = [
            ChatTurn(message=f"q{n}", reply=f"r{n}", result_ids=[1] if n else []) for n in range(12)
        ]
        turns.append(ChatTurn(message="", reply="ghost"))
        messages = history_messages(turns, {1: ("Fauda", 2015)}, keep=3)
        # Only the last 3 are considered; the empty message is skipped.
        assert [m.text for m in messages if isinstance(m, UserText)] == ["q10", "q11"]
        assert [m.text for m in messages if isinstance(m, AssistantText)] == [
            'r10\nShown: [1, "Fauda", 2015]',
            'r11\nShown: [1, "Fauda", 2015]',
        ]


def _profile() -> Any:
    return make_profile()
