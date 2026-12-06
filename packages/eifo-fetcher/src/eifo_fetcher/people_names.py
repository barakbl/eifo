"""Fill in people's Hebrew names from TMDB, a batch at a time.

Which people are next is the catalog's to say (most credits on Israeli services
first, never asked before), and what to keep is its to decide (a Hebrew name
already held is never replaced), so this only asks TMDB and reports. A person
whose lookup fails is left out of the report: they stay in the queue and are
asked again next time, which is what makes an interrupted backfill resumable.

TMDB is asked at the pace of ``[enrich.rate_limits] tmdb`` when that is set,
else ``[tmdb] rate_limit_rps``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from eifo_core import ingest as wire
from eifo_core.settings import Settings
from eifo_fetcher.ingest import IngestClient
from eifo_fetcher.tmdb import PersonHebrewNames, TmdbClient

logger = logging.getLogger("eifo.fetch.people_names")

#: Failures in a row after which the run stops. A person that does not exist is
#: one thing; TMDB being down is another, and asking two hundred thousand times
#: would not change the answer.
MAX_CONSECUTIVE_FAILURES = 20

#: People handled per run of the nightly enrich, unless ``--limit`` says more.
NIGHTLY_LIMIT = 200


@dataclass(slots=True)
class NamesTally:
    """What a run of this step did."""

    asked: int = 0
    named: int = 0
    aliased: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    stopped_early: bool = False


def tmdb_rate(settings: Settings) -> float:
    """Requests per second to TMDB for this step.

    ``[enrich.rate_limits] tmdb`` wins when the operator set it, so the
    backfill can be slowed without touching the nightly run's pace.
    """
    return settings.enrich.rate_limit_for("tmdb", settings.tmdb.rate_limit_rps) or (
        settings.tmdb.rate_limit_rps
    )


def fill_people_names(
    api: IngestClient,
    tmdb: TmdbClient,
    *,
    limit: int | None,
    page: int = wire.PEOPLE_NAMES_PAGE,
) -> NamesTally:
    """Ask TMDB about the next ``limit`` people (all of them if None).

    Never raises for one person's failure; stops, with ``stopped_early`` set,
    after :data:`MAX_CONSECUTIVE_FAILURES` in a row.
    """
    tally = NamesTally()
    cursor: tuple[int, int] | None = None
    in_a_row = 0

    while limit is None or tally.asked + tally.failed < limit:
        size = page if limit is None else min(page, limit - tally.asked - tally.failed)
        wanted = api.people_wanted(limit=size, after=cursor)
        if not wanted:
            break

        answers: list[dict[str, Any]] = []
        for row in wanted:
            cursor = (int(row["credits"]), int(row["id"]))
            try:
                names = _lookup(tmdb, int(row["tmdb_id"]))
            except httpx.HTTPError as exc:
                tally.failed += 1
                in_a_row += 1
                tally.errors.append(f"person {row['id']} (tmdb {row['tmdb_id']}): {exc}")
                logger.warning("person %s: TMDB lookup failed: %s", row["id"], exc)
                if in_a_row >= MAX_CONSECUTIVE_FAILURES:
                    tally.stopped_early = True
                    break
                continue
            in_a_row = 0
            answers.append(
                {
                    "person_id": int(row["id"]),
                    "name_he": names.name_he,
                    "aliases_he": names.aliases_he,
                }
            )

        if answers:
            stored = api.store_people_names(answers)
            tally.asked += int(stored.get("checked", len(answers)))
            tally.named += int(stored.get("named", 0))
            tally.aliased += int(stored.get("aliased", 0))
            logger.info(
                "people names: %d asked, %d got a Hebrew name so far", tally.asked, tally.named
            )
        if tally.stopped_early:
            logger.error("TMDB failed %d times in a row; stopping", MAX_CONSECUTIVE_FAILURES)
            break
        if len(wanted) < size:
            break
    return tally


def _lookup(tmdb: TmdbClient, tmdb_id: int) -> PersonHebrewNames:
    """TMDB's Hebrew names for one person; a person TMDB has dropped has none.

    A 404 is an answer, not a failure: the person is gone, and leaving them
    unchecked would put the same dead id at the head of the queue every night.
    """
    try:
        return tmdb.person_names(tmdb_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return PersonHebrewNames()
        raise


def describe_coverage(coverage: dict[str, Any]) -> list[str]:
    """The report a backfill ends with."""
    on_services = int(coverage["on_israeli_services"])
    named = int(coverage["on_israeli_services_with_name_he"])
    top = int(coverage["top"])
    top_named = int(coverage["top_with_name_he"])
    people = int(coverage["people"])

    def share(part: int, whole: int) -> str:
        return f"{part / whole:.1%}" if whole else "n/a"

    return [
        f"people with a Hebrew name: {coverage['with_name_he']} of {people} "
        f"({share(int(coverage['with_name_he']), people)})",
        f"people with credits on titles offered now: {named} of {on_services} "
        f"({share(named, on_services)}) have one",
        f"top {top} of those by credits: {top_named} ({share(top_named, top)}) have one",
        f"still to ask TMDB: {coverage['unchecked']}",
    ]
