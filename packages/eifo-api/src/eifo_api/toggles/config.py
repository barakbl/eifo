"""What the toggle contract reads from the environment, and who a caller is."""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field

from fastapi import Request

Network = ipaddress.IPv4Network | ipaddress.IPv6Network
Address = ipaddress.IPv4Address | ipaddress.IPv6Address

ADMIN_TOKEN_ENV = "MIFAL_ADMIN_TOKEN"
SMOKE_TOKEN_ENV = "MIFAL_SMOKE_TOKEN"
TRUSTED_PROXIES_ENV = "MIFAL_TRUSTED_PROXIES"


def parse_networks(raw: str) -> list[Network]:
    """``10.0.0.0/8, 127.0.0.1`` to networks; a bare address is a /32 or /128."""
    return [
        ipaddress.ip_network(part.strip(), strict=False) for part in raw.split(",") if part.strip()
    ]


@dataclass(frozen=True)
class ToggleConfig:
    """Tokens and trusted proxies. An empty token refuses every caller."""

    admin_token: str = ""
    smoke_token: str = ""
    trusted_proxies: list[Network] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> ToggleConfig:
        return cls(
            admin_token=os.environ.get(ADMIN_TOKEN_ENV, ""),
            smoke_token=os.environ.get(SMOKE_TOKEN_ENV, ""),
            trusted_proxies=parse_networks(os.environ.get(TRUSTED_PROXIES_ENV, "")),
        )


def _parse(value: str) -> Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _trusted(value: str, networks: list[Network]) -> bool:
    address = _parse(value)
    return address is not None and any(address in network for network in networks)


def client_ip(request: Request, trusted_proxies: list[Network]) -> str:
    """The peer address, unless the peer is a trusted proxy.

    For a trusted peer, ``X-Forwarded-For`` is walked from the right and the
    first hop that is not itself trusted is the client. A header sent by an
    untrusted peer is ignored: the client controls it.
    """
    peer = request.client.host if request.client else ""
    if not peer or not _trusted(peer, trusted_proxies):
        parsed = _parse(peer)
        return str(parsed) if parsed else peer
    header = ",".join(request.headers.getlist("x-forwarded-for"))
    hops = [hop.strip() for hop in header.split(",") if hop.strip()]
    for hop in reversed(hops):
        address = _parse(hop)
        if address is None:
            return peer  # garbage in the chain: do not guess
        if not _trusted(hop, trusted_proxies):
            return str(address)
    first = _parse(hops[0]) if hops else None
    return str(first) if first else peer
