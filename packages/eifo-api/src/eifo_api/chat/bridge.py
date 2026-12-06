"""Eifo's MCP tools, called in process as the member, and the tap on them.

No new data path: the tools are the ones ``eifo-mcp`` serves, and they reach
the catalog the way every client does, over HTTP to this app (in process, see
:class:`~eifo_api.remote_mcp.InProcessTransport`) with a bearer token. The
token's scope is checked by ``scopes.allows`` and the rate limiter counts the
call. Nothing here is trusted because it is local.

The tap sits on the client's ``get()``. The model reads what the tool shapes;
the UI gets the API's raw ``TitleCard`` objects, in result order, from the same
response - no second request.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult

from eifo_api.chat.models.base import ToolSpec
from eifo_api.chat.prompt import CHAT_TOOLS, MAX_CHAT_RESULTS, build_tool_specs, render_prefix
from eifo_api.remote_mcp import InProcessTransport
from eifo_mcp.client import EifoClient
from eifo_mcp.server import build_server

#: The member's token for the call in flight; read by the client per request.
_TOKEN: contextvars.ContextVar[str] = contextvars.ContextVar("chat_token")
#: Where the tap puts the cards of the call in flight.
_CARDS: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "chat_cards", default=None
)

#: The page of ``/titles`` the call in flight asks for (the "+N more" button).
_PAGE: contextvars.ContextVar[int] = contextvars.ContextVar("chat_page", default=1)

#: Query parameters that say how many results to bring back.
_LIMIT_PARAMS = ("page_size", "limit")
#: Endpoints whose answer is a page of cards, or of arrivals wrapping one.
_CARD_PAGES = ("/titles", "/whats-new")


def _is_similar(path: str) -> bool:
    return path.startswith("/titles/") and path.endswith("/similar")


def cards_of(path: str, payload: Any) -> list[dict[str, Any]]:
    """The raw title cards in an API answer, in order; none for anything else."""
    if path == "/me/for-you" and isinstance(payload, list):
        entries: list[Any] = payload
    elif (path in _CARD_PAGES or _is_similar(path)) and isinstance(payload, dict):
        entries = payload.get("items") or []
    else:
        return []
    cards: list[dict[str, Any]] = []
    for entry in entries:
        # An arrival wraps its title; every other entry is the card.
        card = entry.get("title") if path == "/whats-new" and isinstance(entry, dict) else entry
        if isinstance(card, dict) and "id" in card:
            cards.append(card)
    return cards


class TappedClient(EifoClient):
    """An :class:`EifoClient` that caps result counts and records the cards."""

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        capped = dict(params or {})
        for key in _LIMIT_PARAMS:
            value = capped.get(key)
            if isinstance(value, int) and value > MAX_CHAT_RESULTS:
                capped[key] = MAX_CHAT_RESULTS
        if path == "/titles":
            # The server, not the model, decides the page: the cards behind
            # "+N more" are then already in the browser.
            capped["page_size"] = MAX_CHAT_RESULTS
            capped["page"] = _PAGE.get()
        payload = super().get(path, capped)
        collector = _CARDS.get()
        if collector is not None:
            collector.extend(cards_of(path, payload))
        return payload


@dataclass(frozen=True)
class ToolResult:
    """What one tool call gives back."""

    #: For the model: the shaped compact JSON, or an error as text.
    text: str
    #: For the UI: the API's raw title cards, in result order.
    cards: list[dict[str, Any]]
    is_error: bool = False


def _current_token() -> str:
    try:
        return _TOKEN.get()
    except LookupError:
        raise PermissionError("No chat token on this call.") from None


class ChatTools:
    """The chat subset of the MCP tools, built once per process."""

    def __init__(self, app: FastAPI) -> None:
        origin = (app.state.settings.public_origin or "").rstrip("/") or "http://localhost"
        self._client = TappedClient(
            origin, _current_token, http=httpx.Client(transport=InProcessTransport(app))
        )
        self._server: MCPServer = build_server(self._client)
        self._prefix: str | None = None
        self._specs: tuple[ToolSpec, ...] = ()

    async def prefix(self) -> str:
        """The fixed system prefix: the rules, then the six tools."""
        if self._prefix is None:
            specs = build_tool_specs(await self._server.list_tools())
            self._specs = tuple(
                ToolSpec(spec["name"], spec["description"], spec["parameters"]) for spec in specs
            )
            self._prefix = render_prefix(specs)
        return self._prefix

    async def specs(self) -> tuple[ToolSpec, ...]:
        """The tools as the model API wants them, in the prefix's order."""
        await self.prefix()
        return self._specs

    async def call(
        self, token: str, name: str, arguments: dict[str, Any], page: int = 1
    ) -> ToolResult:
        """Run one tool as the holder of ``token``.

        Must run on the event loop that serves the app: the tool's request to
        the API is handed back to it. A tool's error comes back as text.
        """
        if name not in CHAT_TOOLS:
            return ToolResult(f"Unknown tool {name}.", [], is_error=True)
        cards: list[dict[str, Any]] = []
        token_mark = _TOKEN.set(token)
        cards_mark = _CARDS.set(cards)
        page_mark = _PAGE.set(max(1, page))
        try:
            result = await self._server.call_tool(name, arguments)
        except (ToolError, MCPError) as error:
            return ToolResult(str(error), [], is_error=True)
        finally:
            _PAGE.reset(page_mark)
            _CARDS.reset(cards_mark)
            _TOKEN.reset(token_mark)
        if not isinstance(result, CallToolResult):  # a tool asking the client for input
            return ToolResult("That tool needs input chat cannot give.", [], is_error=True)
        text = "".join(block.text for block in result.content if hasattr(block, "text"))
        return ToolResult(text, cards, is_error=bool(result.is_error))


def get_chat_tools(app: FastAPI) -> ChatTools:
    """The process's one :class:`ChatTools`, built on first use."""
    tools: ChatTools | None = getattr(app.state, "chat_tools", None)
    if tools is None:
        tools = ChatTools(app)
        app.state.chat_tools = tools
    return tools
