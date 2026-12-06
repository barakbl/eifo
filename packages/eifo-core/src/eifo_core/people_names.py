"""Hebrew names for people: which to ask TMDB about, and what to keep.

``people.name_he`` was filled for under one person in a hundred, so a person
could almost never be found by their Hebrew name. TMDB knows most of them
(``/person/{id}/translations`` and ``also_known_as``); this module is the
catalog's side of asking - the queue, and the write that never overwrites.

**The queue is ordered by use.** A person with credits on titles an Israeli
service offers now is the one a member will search for, so they come first,
most credits first; everyone else follows. ``names_checked_at`` is what makes
it a queue: a person leaves it when asked, so the work resumes where it
stopped, and somebody TMDB has no Hebrew name for is not asked again every
night.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from eifo_core.hebrew import has_hebrew, join_aliases, split_aliases
from eifo_core.models import Availability, Credit, Person
from eifo_core.types import utcnow

#: The share of people reported as "the top of the catalog".
TOP_PEOPLE = 5000


@dataclass(frozen=True, slots=True)
class PersonToCheck:
    """One person TMDB should be asked about, and where they sit in the queue."""

    id: int
    tmdb_id: int
    credits: int


@dataclass(frozen=True, slots=True)
class NamesStored:
    """What one batch of answers changed."""

    checked: int = 0
    named: int = 0
    aliased: int = 0


@dataclass(frozen=True, slots=True)
class NamesCoverage:
    """How many people can be found by their Hebrew name."""

    people: int
    with_name_he: int
    unchecked: int
    #: People with credits on titles an Israeli service offers now.
    on_israeli_services: int
    on_israeli_services_with_name_he: int
    #: The ``top`` of those, by credits.
    top: int
    top_with_name_he: int


def _israeli_credits() -> Select[tuple[int, int]]:
    """Credits per person, on titles some service offers right now."""
    offered = select(Availability.title_id).where(Availability.is_current.is_(True))
    return (
        select(Credit.person_id.label("person_id"), func.count(Credit.id).label("n"))
        .where(Credit.title_id.in_(offered))
        .group_by(Credit.person_id)
    )


def people_to_check(
    session: Session,
    *,
    limit: int,
    after: tuple[int, int] | None = None,
) -> list[PersonToCheck]:
    """The next people to ask TMDB about: most credits on Israeli services first.

    Args:
        after: ``(credits, id)`` of the last person already handled. A person
            whose lookup failed stays in the queue, so the caller pages past
            them with this rather than being handed them again.
    """
    israeli = _israeli_credits().subquery()
    credits = func.coalesce(israeli.c.n, 0)
    statement = (
        select(Person.id, Person.tmdb_id, credits)
        .outerjoin(israeli, israeli.c.person_id == Person.id)
        .where(Person.tmdb_id.is_not(None), Person.names_checked_at.is_(None))
    )
    if after is not None:
        seen_credits, seen_id = after
        statement = statement.where(
            or_(credits < seen_credits, and_(credits == seen_credits, Person.id > seen_id))
        )
    rows = session.execute(statement.order_by(credits.desc(), Person.id).limit(limit)).all()
    return [
        PersonToCheck(id=person_id, tmdb_id=tmdb_id, credits=int(n))
        for person_id, tmdb_id, n in rows
        if tmdb_id is not None
    ]


def store_names(
    session: Session,
    answers: list[tuple[int, str | None, list[str]]],
) -> NamesStored:
    """Record what TMDB said, never replacing a Hebrew name already held.

    Each answer is ``(person_id, name_he, other_spellings)``. An answer with
    nothing in it still counts as asked. A name that is not in Hebrew letters
    is ignored, and the main name is never also kept as an alias.
    """
    checked = named = aliased = 0
    now = utcnow()
    for person_id, name_he, others in answers:
        person = session.get(Person, person_id)
        if person is None:
            continue
        checked += 1
        person.names_checked_at = now

        name = (name_he or "").strip()
        if name and has_hebrew(name) and not person.name_he:
            person.name_he = name
            named += 1

        known = split_aliases(person.aliases_he)
        wanted = [other.strip() for other in others if has_hebrew(other)]
        merged = join_aliases([*known, *(w for w in wanted if w != person.name_he)])
        if merged != person.aliases_he:
            person.aliases_he = merged
            aliased += 1
    session.flush()
    return NamesStored(checked=checked, named=named, aliased=aliased)


def names_coverage(session: Session, *, top: int = TOP_PEOPLE) -> NamesCoverage:
    """Where the Hebrew names stand, for the report a backfill ends with."""
    people = session.scalar(select(func.count(Person.id))) or 0
    with_name = session.scalar(select(func.count(Person.id)).where(Person.name_he.is_not(None)))
    unchecked = session.scalar(
        select(func.count(Person.id)).where(
            Person.tmdb_id.is_not(None), Person.names_checked_at.is_(None)
        )
    )

    israeli = _israeli_credits().subquery()
    on_services = session.scalar(select(func.count()).select_from(israeli)) or 0
    on_services_named = session.scalar(
        select(func.count(Person.id))
        .join(israeli, israeli.c.person_id == Person.id)
        .where(Person.name_he.is_not(None))
    )
    best = (
        select(israeli.c.person_id)
        .order_by(israeli.c.n.desc(), israeli.c.person_id)
        .limit(top)
        .subquery()
    )
    top_count = session.scalar(select(func.count()).select_from(best)) or 0
    top_named = session.scalar(
        select(func.count(Person.id))
        .join(best, best.c.person_id == Person.id)
        .where(Person.name_he.is_not(None))
    )
    return NamesCoverage(
        people=people,
        with_name_he=with_name or 0,
        unchecked=unchecked or 0,
        on_israeli_services=on_services,
        on_israeli_services_with_name_he=on_services_named or 0,
        top=top_count,
        top_with_name_he=top_named or 0,
    )
