"""A scripted model that replays recorded parts, for tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from eifo_api.chat.messages import Part, StopReason, Usage
from eifo_api.chat.models.base import Finish, ModelRequest, ModelStream
from eifo_core.settings import ChatCapabilities


@dataclass(frozen=True, slots=True)
class Turn:
    """One recorded model step."""

    parts: tuple[Part, ...] = ()
    usage: Usage = field(default_factory=Usage)
    stop: StopReason = "done"


class FakeChatModel:
    """Replays one ``Turn`` per ``stream`` call and remembers what it was asked."""

    def __init__(
        self,
        script: list[Turn],
        *,
        label: str = "Fake",
        capabilities: ChatCapabilities | None = None,
    ) -> None:
        self.label = label
        self.capabilities = capabilities or ChatCapabilities()
        self._script = list(script)
        self.requests: list[ModelRequest] = []
        self.warmed: list[ModelRequest] = []

    async def stream(self, request: ModelRequest) -> ModelStream:
        if not self._script:
            raise AssertionError("FakeChatModel script is exhausted")
        self.requests.append(request)
        return ModelStream(_replay(self._script.pop(0)))

    async def warm(self, prefix: ModelRequest) -> None:
        self.warmed.append(prefix)


async def _replay(turn: Turn) -> AsyncIterator[Part | Finish]:
    for part in turn.parts:
        yield part
    yield Finish(turn.usage, turn.stop)
