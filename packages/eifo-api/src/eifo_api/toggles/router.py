"""The ``/__mifal/`` router implementing mifal's toggle contract (docs/toggles.md)."""

from __future__ import annotations

import hmac
import ipaddress
import logging
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from eifo_api.deps import SessionDep, SettingsDep
from eifo_api.toggles.config import ToggleConfig, client_ip
from eifo_api.toggles.service import config_of, features_on, mint_session
from eifo_core.models import FeatureTester, FeatureToggle, FeatureToggleHistory
from eifo_core.types import utcnow

logger = logging.getLogger("eifo.toggles")

State = Literal["off", "testers", "on"]
NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$"


class ToggleOut(BaseModel):
    name: str
    description: str
    state: State
    ticket: int | None
    pr: int | None
    created_at: datetime
    changed_at: datetime
    changed_by: str


class ToggleIn(BaseModel):
    state: State | None = None
    description: str | None = Field(default=None, max_length=2000)
    ticket: int | None = None
    pr: int | None = None


class HistoryOut(BaseModel):
    at: datetime
    by: str
    from_state: State | None
    to_state: State
    description: str


class TesterModel(BaseModel):
    ip: str
    label: str = Field(default="", max_length=200)


class TestersIn(BaseModel):
    testers: list[TesterModel]


class WhoAmI(BaseModel):
    ip: str


def _bearer(authorization: str | None) -> str:
    scheme, _, value = (authorization or "").partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


def _same(given: str, expected: str) -> bool:
    """Constant-time; an unset token on either side never matches."""
    return bool(given) and bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def require_admin_token(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> None:
    if not _same(_bearer(authorization), config_of(request).admin_token):
        raise HTTPException(
            401, "Missing or invalid admin token.", headers={"WWW-Authenticate": "Bearer"}
        )


def _out(toggle: FeatureToggle) -> ToggleOut:
    return ToggleOut(
        name=toggle.name,
        description=toggle.description,
        state=toggle.state,  # type: ignore[arg-type]
        ticket=toggle.ticket,
        pr=toggle.pr,
        created_at=toggle.created_at,
        changed_at=toggle.changed_at,
        changed_by=toggle.changed_by,
    )


def _testers(db: Session) -> list[TesterModel]:
    rows = db.scalars(select(FeatureTester).order_by(FeatureTester.ip))
    return [TesterModel(ip=row.ip, label=row.label) for row in rows]


# Never cached: ``caching.PRIVATE_PREFIXES`` marks this prefix no-store, errors too.
router = APIRouter(prefix="/__mifal")
guard = [Depends(require_admin_token)]


@router.get("/toggles", dependencies=guard)
def list_toggles(db: SessionDep) -> list[ToggleOut]:
    return [_out(row) for row in db.scalars(select(FeatureToggle).order_by(FeatureToggle.name))]


@router.put("/toggles/{name}", dependencies=guard)
def put_toggle(
    name: Annotated[str, Path(pattern=NAME_PATTERN)],
    body: ToggleIn,
    db: SessionDep,
    x_mifal_actor: Annotated[str | None, Header()] = None,
) -> ToggleOut:
    actor = (x_mifal_actor or "mifal")[:100]
    now = utcnow()
    toggle = db.get(FeatureToggle, name)
    before = toggle.state if toggle else None
    if toggle is None:
        toggle = FeatureToggle(
            name=name,
            state="off",
            description="",
            created_at=now,
            changed_at=now,
            changed_by=actor,
        )
        db.add(toggle)
    description_changed = body.description is not None and body.description != toggle.description
    if body.description is not None:
        toggle.description = body.description
    if "ticket" in body.model_fields_set:
        toggle.ticket = body.ticket
    if "pr" in body.model_fields_set:
        toggle.pr = body.pr
    if body.state is not None:
        toggle.state = body.state
    if before is None or toggle.state != before or description_changed:
        toggle.changed_at = now
        toggle.changed_by = actor
        db.add(
            FeatureToggleHistory(
                name=name,
                at=now,
                by=actor,
                from_state=before,
                to_state=toggle.state,
                description=toggle.description,
            )
        )
    db.commit()
    db.refresh(toggle)
    return _out(toggle)


@router.get("/toggles/{name}/history", dependencies=guard)
def toggle_history(
    name: Annotated[str, Path(pattern=NAME_PATTERN)], db: SessionDep
) -> list[HistoryOut]:
    if db.get(FeatureToggle, name) is None:
        raise HTTPException(404, f"No toggle {name!r}.")
    rows = db.scalars(
        select(FeatureToggleHistory)
        .where(FeatureToggleHistory.name == name)
        .order_by(FeatureToggleHistory.at.desc(), FeatureToggleHistory.id.desc())
    )
    return [
        HistoryOut(
            at=row.at,
            by=row.by,
            from_state=row.from_state,  # type: ignore[arg-type]
            to_state=row.to_state,  # type: ignore[arg-type]
            description=row.description,
        )
        for row in rows
    ]


@router.get("/testers", dependencies=guard)
def get_testers(db: SessionDep) -> list[TesterModel]:
    return _testers(db)


@router.put("/testers", dependencies=guard)
def put_testers(body: TestersIn, db: SessionDep) -> list[TesterModel]:
    wanted: dict[str, str] = {}
    for tester in body.testers:
        try:
            address = str(ipaddress.ip_address(tester.ip.strip()))
        except ValueError:
            raise HTTPException(422, "Not an IP address.") from None
        wanted[address] = tester.label
    for existing in db.scalars(select(FeatureTester)):
        if existing.ip in wanted:
            existing.label = wanted.pop(existing.ip)
        else:
            db.delete(existing)
    for address, label in wanted.items():
        db.add(FeatureTester(ip=address, label=label))
    db.commit()
    return _testers(db)


@router.get("/whoami", dependencies=guard)
def whoami(request: Request) -> WhoAmI:
    return WhoAmI(ip=client_ip(request, config_of(request).trusted_proxies))


@router.post("/session")
def create_session(
    request: Request,
    db: SessionDep,
    settings: SettingsDep,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """A session for the smoke user. The admin token does not work here."""
    config: ToggleConfig = config_of(request)
    ip = client_ip(request, config.trusted_proxies)
    if not _same(_bearer(authorization), config.smoke_token):
        logger.warning("smoke session denied: bad token (ip=%s)", ip)
        raise HTTPException(
            401, "Missing or invalid smoke token.", headers={"WWW-Authenticate": "Bearer"}
        )
    if not ip or db.get(FeatureTester, ip) is None:
        logger.warning("smoke session denied: ip not in testers (ip=%s)", ip)
        raise HTTPException(403, "Client IP is not in the testers list.")
    logger.warning("smoke session issued (ip=%s)", ip)
    return mint_session(db, settings)


#: Public: which toggles are on for the caller, for the web app to switch on.
#: Answers differ by caller, so ``caching.PRIVATE_PREFIXES`` marks it no-store.
features_router = APIRouter()


@features_router.get("/features")
def features(request: Request) -> dict[str, list[str]]:
    return {"features": features_on(request)}
