"""The chat figures at /metrics: they exist, move with turns, and hold no text."""

from __future__ import annotations

import re

import pytest
from chat_admin_support import SECRET_MESSAGE, install, set_toggle
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import SignIn
from providers import GOOGLE_EMAIL
from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker
from turn_fakes import StubTools

from eifo_api.chat.messages import ToolCallDone
from eifo_api.chat.models.fake import FakeChatModel, Turn
from eifo_api.chat.runtime import ChatRuntime
from eifo_api.security import CSRF_HEADER
from eifo_core.enums import MemberRole
from eifo_core.models import Member

TOKEN = "chat-metrics-token"
TURNS = "/api/v1/me/chat/turns"


@pytest.fixture(autouse=True)
def _member(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        session.add(Member(email=GOOGLE_EMAIL, role=MemberRole.MEMBER))
        session.commit()


def scrape(client: TestClient, app: FastAPI) -> str:
    app.state.settings.metrics_token = SecretStr(TOKEN)
    response = client.get("/api/v1/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    return response.text


def value(text: str, series: str) -> float:
    """The number on the line that starts with ``series`` exactly (0 when absent)."""
    match = re.search(rf"^{re.escape(series)} (\S+)$", text, re.MULTILINE)
    return float(match.group(1)) if match else 0.0


def test_turns_and_busy_rejections_are_counted_without_text(
    client: TestClient,
    app: FastAPI,
    session_factory: sessionmaker[Session],
    sign_in: SignIn,
) -> None:
    call = ToolCallDone("c1", "search_titles", {"genres": ["Comedy"]})
    model = FakeChatModel([Turn((call,), stop="tools")])
    runtime = install(app, model)
    csrf = sign_in()
    set_toggle(session_factory)
    before = scrape(client, app)

    answered = client.post(
        TURNS, json={"message": SECRET_MESSAGE, "lang": "en"}, headers={CSRF_HEADER: csrf}
    )
    assert answered.status_code == 200
    # A full line turns the next one away.
    runtime.queue.size = 0
    runtime.queue.admit(-1)
    busy = client.post(TURNS, json={"message": SECRET_MESSAGE}, headers={CSRF_HEADER: csrf})
    assert busy.status_code == 429
    after = scrape(client, app)

    listed = 'eifo_chat_turns_total{outcome="listed",reason=""}'
    assert value(after, listed) == value(before, listed) + 1
    rejections = "eifo_chat_busy_rejections_total"
    assert value(after, rejections) == value(before, rejections) + 1
    count = 'eifo_chat_done_seconds_count{profile="local"}'
    assert value(after, count) == value(before, count) + 1
    assert 'eifo_chat_first_cards_seconds_count{profile="local"}' in after
    assert "eifo_chat_tokens_per_second_bucket" in after
    assert "eifo_chat_queue_depth 0.0" in after
    assert "eifo_chat_runtime_up 1.0" in after
    chat_lines = [line for line in after.splitlines() if line.startswith("eifo_chat")]
    assert chat_lines
    assert not any(SECRET_MESSAGE in line or GOOGLE_EMAIL in line for line in chat_lines)
    labels = {m for line in chat_lines for m in re.findall(r"(\w+)=\"", line)}
    assert labels <= {"outcome", "reason", "profile", "le"}


def test_the_runtime_figure_is_absent_while_chat_is_off(client: TestClient, app: FastAPI) -> None:
    app.state.chat_runtime = ChatRuntime(
        app, model_factory=lambda profile: FakeChatModel([]), tools=StubTools({})
    )
    text = scrape(client, app)
    assert "# TYPE eifo_chat_runtime_up gauge" in text
    assert not re.search(r"^eifo_chat_runtime_up ", text, re.MULTILINE)
    assert "eifo_chat_queue_depth 0.0" in text


def test_a_down_runtime_reads_zero(
    client: TestClient, app: FastAPI, session_factory: sessionmaker[Session]
) -> None:
    class Down(FakeChatModel):
        async def healthy(self) -> bool:
            return False

    app.state.chat_runtime = ChatRuntime(
        app, model_factory=lambda profile: Down([]), tools=StubTools({})
    )
    set_toggle(session_factory)
    assert "eifo_chat_runtime_up 0.0" in scrape(client, app)
