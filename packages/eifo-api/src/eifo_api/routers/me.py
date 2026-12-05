"""The signed-in user's own data.

Every route here is scoped to ``principal.user`` - no handler takes a user id
from the request, so there is no object for a caller to walk sideways through.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from eifo_api.converters import hydrate_titles, to_user, to_user_item
from eifo_api.deps import CsrfDep, PrincipalDep, SessionDep
from eifo_api.schemas import (
    ApiTokenCreate,
    ApiTokenCreated,
    ApiTokenOut,
    ItemUpsert,
    Leaning,
    ListService,
    MeResponse,
    Page,
    ProfilePatch,
    RatedTitleOut,
    TasteOut,
    UserItemOut,
    UserOut,
)
from eifo_core import notes, taste
from eifo_core.enums import ItemStatus
from eifo_core.models import (
    NOTE_MAX_LENGTH,
    NOTE_STORED_MAX_LENGTH,
    ApiToken,
    Availability,
    Source,
    Title,
    User,
    UserItem,
)
from eifo_core.tokens import CHAT_TOKEN_NAME, hash_token, new_api_token
from eifo_core.types import utcnow

router = APIRouter(tags=["user"])

MAX_PAGE_SIZE = 100

#: How many tokens one account may hold at once.
#:
#: Not a security boundary - it is a tidiness one. A list nobody prunes is a
#: list nobody reads, and the value of `last_used_at` is being able to see
#: which of a handful is doing nothing.
MAX_TOKENS = 10
DEFAULT_PAGE_SIZE = 24


@router.get("/me", response_model=MeResponse, summary="The signed-in user")
def read_me(principal: PrincipalDep) -> MeResponse:
    """Who you are, and the CSRF token to write with."""
    return MeResponse(
        user=to_user(principal.user),
        csrf_token=principal.csrf_token,
        is_admin=principal.is_admin,
        token_scope=principal.scope,
    )


@router.patch("/me", response_model=UserOut, summary="Update your profile")
def update_me(
    patch: ProfilePatch,
    principal: PrincipalDep,
    _csrf: CsrfDep,
    session: SessionDep,
) -> UserOut:
    """Apply the supplied fields; anything omitted is left as it was."""
    user = principal.user
    changes = patch.model_dump(exclude_unset=True)

    if "display_name" in changes:
        user.display_name = _clean_display_name(changes["display_name"])
    if "handle" in changes:
        user.handle = _claim_handle(session, user, changes["handle"])
    if "my_source_ids" in changes:
        user.my_source_ids = _known_source_ids(session, changes["my_source_ids"])
    if "is_public" in changes:
        user.is_public = _resolve_visibility(user, changes["is_public"])

    session.commit()
    return to_user(user)


@router.delete("/me", status_code=204, summary="Delete your account")
def delete_me(principal: PrincipalDep, _csrf: CsrfDep, session: SessionDep) -> Response:
    """Immediate hard delete of the user, their sessions and their items.

    No soft-delete and no grace period: this is the user's own data, not
    catalog data we might want back (docs.internal/09-auth-privacy.md).
    """
    session.delete(principal.user)
    session.commit()
    return Response(status_code=204)


#: How much of a token is shown afterwards. Enough to tell two apart at a
#: glance, far short of enough to reconstruct one: what follows the prefix is
#: 256 bits, and four characters of it is not a start.
HINT_LENGTH = 4


@router.get("/me/tokens", response_model=list[ApiTokenOut], summary="Your API tokens")
def list_my_tokens(principal: PrincipalDep, session: SessionDep) -> list[ApiTokenOut]:
    """Every token you hold, newest first.

    Without the tokens. They are shown once, at creation, and nothing here can
    show one again - which is the point of storing only the hash.
    """
    rows = session.scalars(
        select(ApiToken)
        # Only the ones made here. An app's hourly tokens belong to its
        # connection, listed and revoked under "Connected apps".
        .where(
            ApiToken.user_id == principal.user.id,
            ApiToken.client_id.is_(None),
            # The chat assistant's hourly token is not the member's to manage.
            ApiToken.name != CHAT_TOKEN_NAME,
        )
        .order_by(ApiToken.created_at.desc())
    ).all()
    return [
        ApiTokenOut(
            name=row.name,
            hint=row.token_hash[:HINT_LENGTH],
            scope=row.scope,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
        )
        for row in rows
    ]


@router.post(
    "/me/tokens",
    response_model=ApiTokenCreated,
    status_code=201,
    summary="Issue an API token",
)
def create_my_token(
    body: ApiTokenCreate,
    principal: PrincipalDep,
    _csrf: CsrfDep,
    session: SessionDep,
) -> ApiTokenCreated:
    """Issue a token, and return it the one time it is readable.

    Only a browser may do this, never a token. A credential that can mint more
    credentials turns one leaked token into permanent access that revoking the
    original does not touch - so minting stays with the thing that required a
    person and an identity provider.
    """
    if principal.via_token:
        raise HTTPException(
            status_code=403,
            detail="Sign in to issue a token. A token cannot issue another one.",
        )
    if body.name.strip() == CHAT_TOKEN_NAME:
        raise HTTPException(status_code=422, detail="That name is reserved. Pick another.")
    made_here = [
        token
        for token in principal.user.api_tokens
        if token.client_id is None and token.name != CHAT_TOKEN_NAME
    ]
    if len(made_here) >= MAX_TOKENS:
        raise HTTPException(
            status_code=409,
            detail=f"You already have {MAX_TOKENS} tokens. Revoke one first.",
        )

    token = new_api_token()
    row = ApiToken(
        token_hash=hash_token(token),
        user_id=principal.user.id,
        name=body.name.strip(),
        scope=body.scope,
    )
    session.add(row)
    session.commit()

    return ApiTokenCreated(
        name=row.name,
        hint=row.token_hash[:HINT_LENGTH],
        scope=row.scope,
        created_at=row.created_at,
        last_used_at=None,
        token=token,
    )


@router.delete("/me/tokens/{hint}", status_code=204, summary="Revoke an API token")
def revoke_my_token(
    hint: str,
    principal: PrincipalDep,
    _csrf: CsrfDep,
    session: SessionDep,
) -> Response:
    """Revoke one of your tokens, by the hint the list shows.

    Scoped to your own tokens by the query rather than checked afterwards, so
    there is no path where somebody's hint collides with a stranger's and
    revokes theirs.
    """
    row = session.scalars(
        select(ApiToken).where(
            ApiToken.user_id == principal.user.id,
            ApiToken.token_hash.startswith(hint),
            ApiToken.name != CHAT_TOKEN_NAME,
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="No token of yours matches that.")

    session.delete(row)
    session.commit()
    return Response(status_code=204)


@router.get("/me/taste", response_model=TasteOut, summary="What your ratings say you like")
def my_taste(principal: PrincipalDep, session: SessionDep) -> TasteOut:
    """Your taste, read from your ratings.

    The genres, directors, leads, countries, languages, decades and kinds you
    rate above or below your own average, your favourite and least favourite
    titles, and how your ratings compare with the critics'. Every average is
    pulled toward yours by a couple of imaginary ratings, so a single 10 does
    not make a favourite director - two 9s beat it.
    """
    found = taste.taste(session, principal.user.id)
    return TasteOut(
        rated=found.rated,
        average=found.average,
        distribution=found.distribution,
        against_consensus=found.against_consensus,
        favourites=[RatedTitleOut(**asdict(entry)) for entry in found.favourites],
        dislikes=[RatedTitleOut(**asdict(entry)) for entry in found.dislikes],
        liked={
            facet: [Leaning(**asdict(entry)) for entry in entries]
            for facet, entries in found.liked.items()
        },
        disliked={
            facet: [Leaning(**asdict(entry)) for entry in entries]
            for facet, entries in found.disliked.items()
        },
    )


@router.get("/me/items", response_model=Page[UserItemOut], summary="Your lists")
def list_my_items(
    principal: PrincipalDep,
    session: SessionDep,
    status: Annotated[ItemStatus | None, Query()] = None,
    rated: Annotated[bool | None, Query(description="Only titles you have rated")] = None,
    title_ids: Annotated[
        list[int] | None,
        Query(description="Only these titles. For asking about a page of the catalog."),
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> Page[UserItemOut]:
    """Your entries, newest first, each carrying the title card to render it.

    ``title_ids`` answers a different question from the rest: not "what is on my
    list" but "which of these am I already keeping". A grid showing a page of
    the catalog asks about that page, so the cost of the answer stays the size
    of the screen rather than the size of the list.
    """
    filtered = select(UserItem).where(UserItem.user_id == principal.user.id)
    if status is not None:
        # Naming a list asks whether the title is on it, not whether it is on
        # that one and no other: something both watched and worth rewatching
        # answers to either name.
        column = UserItem.watched if status is ItemStatus.WATCHED else UserItem.want_to_watch
        filtered = filtered.where(column)
    if rated:
        filtered = filtered.where(UserItem.rating.is_not(None))
    if title_ids is not None:
        # Capped at a page: the parameter exists to ask about what is on screen,
        # and an unbounded IN list is a query somebody else writes for us.
        filtered = filtered.where(UserItem.title_id.in_(title_ids[:MAX_PAGE_SIZE]))

    total = session.scalar(select(func.count()).select_from(filtered.subquery())) or 0
    items = list(
        session.scalars(
            filtered.order_by(UserItem.updated_at.desc(), UserItem.title_id)
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    )

    titles = {
        title.id: title for title in hydrate_titles(session, [item.title_id for item in items])
    }

    return Page(
        items=[to_user_item(item, title=titles.get(item.title_id)) for item in items],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get(
    "/me/items/services",
    response_model=list[ListService],
    summary="Where your list can be watched",
)
def my_list_services(
    principal: PrincipalDep,
    session: SessionDep,
    status: Annotated[ItemStatus | None, Query()] = None,
    rated: Annotated[bool | None, Query(description="Only titles you have rated")] = None,
) -> list[ListService]:
    """How much of your list each service carries, most first.

    The question behind a watchlist is which subscription would actually clear
    it, and that is not answerable from a page of it: the answer has to count
    the whole list, so the server counts rather than the grid.

    Only services still being collected. A retired one is not something anybody
    can go and subscribe to, and offering it as an answer would be advice that
    cannot be taken.

    Declared before ``/me/items/{title_id}`` so "services" is read as itself
    rather than as a title id.
    """
    wanted = select(UserItem.title_id).where(UserItem.user_id == principal.user.id)
    if status is not None:
        column = UserItem.watched if status is ItemStatus.WATCHED else UserItem.want_to_watch
        wanted = wanted.where(column)
    if rated:
        wanted = wanted.where(UserItem.rating.is_not(None))

    counted = func.count(func.distinct(Availability.title_id))
    rows = session.execute(
        select(Source.key, Source.name, counted)
        .join(Availability, Availability.source_id == Source.id)
        .where(
            Source.active.is_(True),
            Availability.is_current.is_(True),
            Availability.title_id.in_(wanted),
        )
        .group_by(Source.id)
        # Name breaks the tie so two services with the same count do not swap
        # places between requests for no reason anybody could see.
        .order_by(counted.desc(), Source.name)
    ).all()

    return [ListService(key=key, name=name, title_count=count) for key, name, count in rows]


@router.put("/me/items/{title_id}", response_model=UserItemOut, summary="Add or update an entry")
def upsert_my_item(
    title_id: int,
    body: ItemUpsert,
    principal: PrincipalDep,
    _csrf: CsrfDep,
    session: SessionDep,
) -> UserItemOut:
    """Set list membership, rating or note on one title.

    Partial: only the fields present in the body change, and an explicit null
    clears one. Clearing the last of them removes the row rather than leaving
    an entry that says nothing.
    """
    if session.get(Title, title_id) is None:
        raise HTTPException(status_code=404, detail=f"No title with id {title_id}")

    item = _find_item(session, principal.user, title_id)
    if item is None:
        item = UserItem(user_id=principal.user.id, title_id=title_id)
        session.add(item)

    changes = body.model_dump(exclude_unset=True)
    # Each list is its own field, so setting one leaves the other exactly as it
    # was. A null means "take it off that list", not "clear both".
    if "want_to_watch" in changes:
        item.want_to_watch = bool(changes["want_to_watch"])
    if "watched" in changes:
        item.watched = bool(changes["watched"])
    if "rating" in changes:
        item.rating = changes["rating"]
    if "note" in changes:
        item.note = _clean_note(changes["note"])

    if item.is_empty:
        session.delete(item)
        session.commit()
        return UserItemOut(title_id=title_id, updated_at=utcnow())

    session.commit()
    return to_user_item(item)


@router.delete("/me/items/{title_id}", status_code=204, summary="Remove an entry")
def delete_my_item(
    title_id: int,
    principal: PrincipalDep,
    _csrf: CsrfDep,
    session: SessionDep,
) -> Response:
    """Remove a title from your lists entirely, rating and note included."""
    item = _find_item(session, principal.user, title_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Title {title_id} is not in your lists")

    session.delete(item)
    session.commit()
    return Response(status_code=204)


def _find_item(session: Session, user: User, title_id: int) -> UserItem | None:
    return session.scalars(
        select(UserItem).where(UserItem.user_id == user.id, UserItem.title_id == title_id)
    ).one_or_none()


def _clean_display_name(value: str | None) -> str:
    name = (value or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="A display name cannot be blank.")
    return name


def _clean_note(value: str | None) -> str | None:
    """The note as it is stored: rewritten from scratch, never as it was sent.

    A note with no words in it - whitespace, or formatting around nothing - is
    the same as no note at all.
    """
    note = notes.clean(value)
    if note is None:
        return None
    if note.length > NOTE_MAX_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"A note can be at most {NOTE_MAX_LENGTH:,} characters; this one is "
            f"{note.length:,}.",
        )
    if len(note.html) > NOTE_STORED_MAX_LENGTH:
        raise HTTPException(status_code=422, detail="This note has too much formatting to save.")
    return note.html


def _claim_handle(session: Session, user: User, handle: str | None) -> str | None:
    """Take a handle, unless another account already has it."""
    if handle is None:
        if user.is_public:
            raise HTTPException(
                status_code=422, detail="A public profile needs a handle. Make it private first."
            )
        return None

    taken = session.scalars(
        select(User.id).where(User.handle == handle, User.id != user.id)
    ).one_or_none()
    if taken is not None:
        raise HTTPException(status_code=409, detail=f"The handle {handle!r} is taken.")

    return handle


def _resolve_visibility(user: User, is_public: bool | None) -> bool:
    """Going public requires a handle - that is what the profile URL is."""
    if is_public and not user.handle:
        raise HTTPException(
            status_code=422, detail="Choose a handle before making your profile public."
        )
    return bool(is_public)


def _known_source_ids(session: Session, source_ids: list[int] | None) -> list[int]:
    """Keep the preset honest: only ids of sources that exist, deduplicated.

    A preset naming a source that was never tracked would silently filter the
    catalog down to nothing, which reads as a broken app rather than a stale
    setting.
    """
    wanted = list(dict.fromkeys(source_ids or []))
    if not wanted:
        return []

    known = set(session.scalars(select(Source.id).where(Source.id.in_(wanted))))
    unknown = [source_id for source_id in wanted if source_id not in known]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown source ids: {unknown}")

    return wanted
