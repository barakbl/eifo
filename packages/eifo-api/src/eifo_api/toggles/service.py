"""Evaluating toggles, and the smoke user's session."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from eifo_api.security import SESSION_COOKIE, csrf_token_for, signing_secret
from eifo_api.sessions import start_session
from eifo_api.toggles.config import ToggleConfig, client_ip
from eifo_core.enums import AuthProvider
from eifo_core.models import FeatureTester, FeatureToggle, User
from eifo_core.settings import Settings
from eifo_core.tokens import hash_token

#: The smoke user's identity. It has no email, so it can never match
#: ``admin_emails`` or an invitation: it is not an administrator.
SMOKE_SUBJECT = "mifal-smoke"
SMOKE_NAME = "mifal smoke test"


def config_of(request: Request) -> ToggleConfig:
    config: ToggleConfig = request.app.state.toggle_config
    return config


def _evaluate(db: Session, config: ToggleConfig, request: Request, name: str) -> bool:
    toggle = db.get(FeatureToggle, name)
    if toggle is None or toggle.state == "off":
        return False
    if toggle.state == "on":
        return True
    if toggle.state != "testers":
        return False
    ip = client_ip(request, config.trusted_proxies)
    return bool(ip) and db.get(FeatureTester, ip) is not None


def is_on(request: Request, name: str) -> bool:
    """Whether a toggle is on for the caller of this request.

    ``on`` is on for everyone, ``testers`` only for addresses on the testers
    list, ``off`` and unknown names for nobody.
    """
    with request.app.state.session_factory() as db:
        return _evaluate(db, config_of(request), request, name)


def features_on(request: Request) -> list[str]:
    """The names of every toggle that is on for the caller, sorted."""
    config = config_of(request)
    with request.app.state.session_factory() as db:
        names = db.scalars(select(FeatureToggle.name).where(FeatureToggle.state != "off"))
        return sorted(name for name in names if _evaluate(db, config, request, name))


def smoke_user(db: Session) -> User:
    """The dedicated non-admin smoke user, created on first use."""
    user = db.scalar(
        select(User).where(
            User.auth_provider == AuthProvider.GOOGLE, User.auth_subject == SMOKE_SUBJECT
        )
    )
    if user is None:
        user = User(
            auth_provider=AuthProvider.GOOGLE,
            auth_subject=SMOKE_SUBJECT,
            email=None,
            display_name=SMOKE_NAME,
        )
        db.add(user)
        db.commit()
    return user


def mint_session(db: Session, settings: Settings) -> dict[str, Any]:
    """Sign the smoke user in and describe the session for the caller to use.

    The body gives the cookie to set and the CSRF header to send. The token is
    handed out once and never logged.
    """
    user = smoke_user(db)
    token = start_session(db, user)
    return {
        "user": SMOKE_SUBJECT,
        "cookie": {"name": SESSION_COOKIE, "value": token},
        "csrf_token": csrf_token_for(hash_token(token), signing_secret(settings)),
    }
