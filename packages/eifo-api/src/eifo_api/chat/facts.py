"""Small database reads the turn needs: names for ids, genre ids, taste matches.

Plain functions over a ``Session``. Everything here reads what the member may
see anyway (the catalog, and their own ratings); nothing is written.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from eifo_core import taste
from eifo_core.enums import CreditRole
from eifo_core.models import Credit, Genre, Person, Source, Title

#: A director or lead counts as liked when the member's ratings of their titles average this.
LIKED_AVERAGE = 8.0
#: A cast credit this far down the billing is a lead.
LEAD_BILLING = 3


def title_names(
    session: Session, ids: Collection[int]
) -> dict[int, tuple[str | None, str | None, int | None]]:
    """``{id: (name_en, name_he, year)}`` for the titles that exist."""
    found: dict[int, tuple[str | None, str | None, int | None]] = {}
    wanted = sorted(set(ids))
    for start in range(0, len(wanted), 500):
        rows = session.execute(
            select(Title.id, Title.name_en, Title.name_he, Title.year).where(
                Title.id.in_(wanted[start : start + 500])
            )
        )
        for row in rows:
            found[row.id] = (row.name_en, row.name_he, row.year)
    return found


def pick_name(en: str | None, he: str | None, lang: str) -> str:
    """The name in the member's language, falling back to the other."""
    first, second = (he, en) if lang == "he" else (en, he)
    return first or second or ""


def genre_ids(session: Session, names: Sequence[str]) -> list[int]:
    """Catalog genre ids for English or Hebrew names; unknown names are skipped."""
    ids: list[int] = []
    for name in names:
        folded = name.strip().casefold()
        row = session.scalars(
            select(Genre.id).where(
                (func.lower(Genre.name_en) == folded) | (func.lower(Genre.name_he) == folded)
            )
        ).first()
        if row is not None and row not in ids:
            ids.append(row)
    return ids


def person_name(session: Session, person_id: int, lang: str) -> str | None:
    person = session.get(Person, person_id)
    if person is None:
        return None
    return pick_name(person.name_en, person.name_he, lang) or None


def saved_service_names(session: Session, source_ids: Sequence[object]) -> list[str]:
    """The names of the services the member saved as theirs."""
    ids = [i for i in source_ids if isinstance(i, int)]
    if not ids:
        return []
    return list(
        session.scalars(select(Source.name).where(Source.id.in_(ids)).order_by(Source.name))
    )


def liked_person(
    session: Session, user_id: int, title_ids: Collection[int], lang: str
) -> tuple[str, Literal["director", "lead"]] | None:
    """A director or lead of one of ``title_ids`` whose titles the member rated 8+ on average."""
    if not title_ids:
        return None
    found = taste.taste(session, user_id)
    for facet, role in (("directors", "director"), ("cast", "lead")):
        liked = {
            leaning.id: leaning
            for leaning in found.liked.get(facet, [])
            if leaning.id is not None and leaning.average >= LIKED_AVERAGE
        }
        if not liked:
            continue
        query = select(Credit.person_id).where(
            Credit.title_id.in_(list(title_ids)), Credit.person_id.in_(list(liked))
        )
        if role == "director":
            query = query.where(Credit.role == CreditRole.DIRECTOR)
        else:
            query = query.where(
                Credit.role == CreditRole.CAST, Credit.billing_order <= LEAD_BILLING
            )
        for person_id in session.scalars(query.order_by(Credit.person_id)):
            leaning = liked[person_id]
            name = pick_name(leaning.name, leaning.name_he, lang)
            return name, "director" if role == "director" else "lead"
    return None
