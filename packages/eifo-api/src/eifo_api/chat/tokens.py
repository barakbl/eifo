"""The short-lived READ token the assistant calls the tools with.

One per member, an hour long, stored only as a hash. Because only the hash is
kept, the raw value cannot be read back: it is held in memory and reused until
it is close to expiring. After a restart a new one is minted and the old row
expires on its own.
"""

from __future__ import annotations

import datetime as dt
import threading

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from eifo_core.enums import TokenScope
from eifo_core.models import ApiToken
from eifo_core.tokens import CHAT_TOKEN_LIFETIME, CHAT_TOKEN_NAME, hash_token, new_api_token
from eifo_core.types import utcnow

#: A cached token is replaced this long before it expires, so a call that
#: starts with it does not end with a 401.
RENEW_BEFORE = dt.timedelta(minutes=10)


class ChatTokenMinter:
    """Hands out a READ token for a member, minting one only when needed."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._held: dict[int, tuple[str, dt.datetime]] = {}
        self._lock = threading.Lock()

    def token_for(self, user_id: int) -> str:
        now = utcnow()
        with self._lock:
            held = self._held.get(user_id)
            if held is not None and held[1] - now > RENEW_BEFORE:
                return held[0]
            raw = new_api_token()
            expires_at = now + CHAT_TOKEN_LIFETIME
            with self._session_factory() as session:
                # Tidy as it goes, as the OAuth token endpoint does.
                session.execute(
                    delete(ApiToken).where(
                        ApiToken.user_id == user_id,
                        ApiToken.name == CHAT_TOKEN_NAME,
                        ApiToken.expires_at <= now,
                    )
                )
                session.add(
                    ApiToken(
                        token_hash=hash_token(raw),
                        user_id=user_id,
                        name=CHAT_TOKEN_NAME,
                        scope=TokenScope.READ,
                        expires_at=expires_at,
                    )
                )
                session.commit()
            self._held[user_id] = (raw, expires_at)
            return raw
