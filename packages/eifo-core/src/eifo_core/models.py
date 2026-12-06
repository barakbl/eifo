"""Database schema.

Catalog, ratings and user data; see docs.internal/04-data-model.md for the
reference table-by-table description.

Enum columns are stored as their string *values* in a VARCHAR with a CHECK
constraint (``native_enum=False``) so the schema behaves identically on SQLite
and PostgreSQL.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, ClassVar

from sqlalchemy import (
    CheckConstraint,
    Date,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from eifo_core.enums import (
    AuthProvider,
    CreditRole,
    EnrichOutcome,
    FetchPhase,
    FetchStatus,
    MatchDecision,
    MemberRole,
    OfferType,
    RatingProvider,
    SourceKind,
    TitleKind,
    TokenScope,
)
from eifo_core.hebrew import search_text
from eifo_core.types import UtcDateTime, utcnow


def _enum(enum_cls: type, name: str) -> Enum:
    """A portable VARCHAR + CHECK enum column storing the member values."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        length=32,
        validate_strings=True,
        values_callable=lambda cls: [member.value for member in cls],
    )


class Base(DeclarativeBase):
    """Declarative base carrying the shared type map."""

    type_annotation_map: ClassVar[dict[Any, Any]] = {
        dt.datetime: UtcDateTime,
        dict[str, Any]: JSON,
        list[Any]: JSON,
    }


class TimestampMixin:
    """``created_at`` / ``updated_at`` maintained on the Python side."""

    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Title(TimestampMixin, Base):
    """A canonical movie or series, independent of where it can be watched."""

    __tablename__ = "titles"
    __table_args__ = (
        CheckConstraint(
            "name_en IS NOT NULL OR name_he IS NOT NULL",
            name="ck_titles_has_a_name",
        ),
        Index("ix_titles_type_year", "type", "year"),
        UniqueConstraint("type", "tmdb_id", name="uq_title_tmdb"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[TitleKind] = mapped_column(_enum(TitleKind, "title_kind"))

    # Canonical external anchors. Both nullable: local-only titles (Israeli
    # reality shows, say) exist on neither service.
    #: Unique per media type, not globally: TMDB numbers films and series in
    #: separate namespaces, so movie 105 (Back to the Future) and series 105
    #: (Sex and the City) are different works that share a number. Held as
    #: globally unique, the second one to arrive was silently taken for the
    #: first, and its offers were filed against a title it has nothing to do
    #: with. IMDb ids need no such qualifier - those really are global.
    tmdb_id: Mapped[int | None] = mapped_column(Integer)
    imdb_id: Mapped[str | None] = mapped_column(String(16), unique=True)

    name_en: Mapped[str | None] = mapped_column(String(500))
    name_he: Mapped[str | None] = mapped_column(String(500))
    year: Mapped[int | None]
    overview_en: Mapped[str | None] = mapped_column(Text)
    overview_he: Mapped[str | None] = mapped_column(Text)

    # Paths relative to settings.images_dir, not URLs.
    poster_path: Mapped[str | None] = mapped_column(String(500))
    backdrop_path: Mapped[str | None] = mapped_column(String(500))
    # Where the artwork can be downloaded from; the image pipeline reads this
    # and writes the stored location to poster_path.
    poster_source_url: Mapped[str | None] = mapped_column(String(1000))
    #: Other artwork from the listing that gave ``poster_source_url``, best
    #: first, tried before TMDB's when that one is a dead link.
    poster_backup_urls: Mapped[list[Any] | None]

    runtime_minutes: Mapped[int | None]
    seasons: Mapped[int | None]
    status: Mapped[str | None] = mapped_column(String(50))

    #: ISO 639-1, the language the title was made in ("he", "en").
    original_language: Mapped[str | None] = mapped_column(String(8))
    #: ISO 3166-1 alpha-2, comma separated, in the order the source lists them
    #: ("IL", "IL,FR"). Codes rather than names so the client can render them
    #: in whichever language the reader chose.
    origin_countries: Mapped[str | None] = mapped_column(String(100))

    #: When a member added this title by hand, having watched it somewhere no
    #: tracked service covers - a cinema, a flight, a service nobody collects.
    #: Null for everything a sync or a review brought in.
    #:
    #: The mark, rather than ``added_by_user_id``, because it outlives the
    #: person: an account deleted tomorrow leaves the film, and the ratings
    #: other members gave it, exactly where they were. Never cleared. Whether
    #: the title is still "user added" is a question about today - does any
    #: service carry it yet - and is asked of ``availability``, not stored, so
    #: there is no flag for a sync to forget to flip (:mod:`eifo_core.additions`).
    added_at: Mapped[dt.datetime | None]
    added_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
    )

    credits: Mapped[list[Credit]] = relationship(
        back_populates="title",
        cascade="all, delete-orphan",
        order_by="(Credit.role, Credit.billing_order, Credit.id)",
    )
    availability: Mapped[list[Availability]] = relationship(
        back_populates="title",
        cascade="all, delete-orphan",
    )
    genres: Mapped[list[Genre]] = relationship(
        secondary="title_genres",
        back_populates="titles",
    )
    ratings: Mapped[list[ExternalRating]] = relationship(
        back_populates="title",
        cascade="all, delete-orphan",
    )
    aggregate: Mapped[AggregateScore | None] = relationship(
        back_populates="title",
        cascade="all, delete-orphan",
        uselist=False,
    )
    enrich_attempt: Mapped[EnrichAttempt | None] = relationship(
        back_populates="title",
        cascade="all, delete-orphan",
        uselist=False,
    )
    tmdb_aliases: Mapped[list[TmdbAlias]] = relationship(
        back_populates="title",
        cascade="all, delete-orphan",
    )

    @property
    def display_name(self) -> str:
        """Best available name, Hebrew preferred, for logs and admin output."""
        return self.name_he or self.name_en or f"title#{self.id}"

    def __repr__(self) -> str:
        return f"<Title {self.id} {self.display_name!r} ({self.year})>"


class Genre(Base):
    """TMDB's genre taxonomy, localised."""

    __tablename__ = "genres"

    id: Mapped[int] = mapped_column(primary_key=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    name_en: Mapped[str] = mapped_column(String(100))
    name_he: Mapped[str | None] = mapped_column(String(100))

    titles: Mapped[list[Title]] = relationship(
        secondary="title_genres",
        back_populates="genres",
    )

    def __repr__(self) -> str:
        return f"<Genre {self.id} {self.name_en!r}>"


class Person(TimestampMixin, Base):
    """Someone who worked on a title: a director, a cinematographer, an actor.

    Addressed by ``id``, the way a title is. A person known to TMDB also
    carries ``tmdb_id``; one scraped from an Israeli catalogue has only a name,
    which is all that source knows.
    """

    __tablename__ = "people"
    __table_args__ = (
        CheckConstraint(
            "name_en IS NOT NULL OR name_he IS NOT NULL",
            name="ck_people_has_a_name",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    name_en: Mapped[str | None] = mapped_column(String(200))
    name_he: Mapped[str | None] = mapped_column(String(200))
    #: Other Hebrew spellings of the name (TMDB's ``also_known_as``), joined
    #: with ``" | "``. Searched, never shown in place of ``name_he``.
    aliases_he: Mapped[str | None] = mapped_column(Text)
    #: ``name_he`` and ``aliases_he``, folded by ``eifo_core.hebrew.fold_he``
    #: and kept in step by a mapper event. This is what the people index
    #: searches in Hebrew, because FTS5 cannot fold final letter forms itself.
    search_he: Mapped[str | None] = mapped_column(Text)
    #: When TMDB was last asked for this person's Hebrew names. Null means not
    #: yet, which is what makes the backfill resumable.
    names_checked_at: Mapped[dt.datetime | None] = mapped_column(UtcDateTime)
    profile_source_url: Mapped[str | None] = mapped_column(String(1000))

    credits: Mapped[list[Credit]] = relationship(
        back_populates="person",
        cascade="all, delete-orphan",
    )

    @property
    def display_name(self) -> str:
        """Best available name, Hebrew preferred, for logs and admin output."""
        return self.name_he or self.name_en or f"person#{self.id}"

    def __repr__(self) -> str:
        return f"<Person {self.id} {self.display_name!r}>"


@event.listens_for(Person, "before_insert")
@event.listens_for(Person, "before_update")
def _fold_person_names(_mapper: Any, _connection: Any, person: Person) -> None:
    """Keep ``search_he`` the folded form of the Hebrew names, whoever wrote them."""
    person.search_he = search_text(person.name_he, person.aliases_he)


class Credit(Base):
    """One person's contribution to one title.

    ``source`` records who said so - "tmdb", or the key of the plugin that
    scraped it - because the Israeli catalogues are the only ones that know
    about much of their own cinema, and a claim without a provenance is a
    rumour.
    """

    __tablename__ = "credits"
    __table_args__ = (
        UniqueConstraint("title_id", "person_id", "role", "character", name="uq_credit"),
        Index("ix_credits_person_role", "person_id", "role"),
        Index("ix_credits_title_role", "title_id", "role"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id", ondelete="CASCADE"))
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    role: Mapped[CreditRole] = mapped_column(_enum(CreditRole, "credit_role"))
    #: Who they played, for a cast credit.
    character: Mapped[str | None] = mapped_column(String(300))
    #: Billing order for cast; None for crew, who are shown as listed.
    billing_order: Mapped[int | None]
    source: Mapped[str] = mapped_column(String(50))

    title: Mapped[Title] = relationship(back_populates="credits")
    person: Mapped[Person] = relationship(back_populates="credits")

    def __repr__(self) -> str:
        return f"<Credit title={self.title_id} person={self.person_id} {self.role}>"


class TitleGenre(Base):
    """Join table between titles and genres."""

    __tablename__ = "title_genres"

    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    genre_id: Mapped[int] = mapped_column(
        ForeignKey("genres.id", ondelete="CASCADE"),
        primary_key=True,
    )


class Source(TimestampMixin, Base):
    """A tracked service (Netflix IL, Cellcom TV, Mako VOD, ...).

    Retiring a source sets ``active = False``; its rows are never deleted so the
    UI can badge them as "no longer tracked" instead of losing history.
    """

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[SourceKind] = mapped_column(_enum(SourceKind, "source_kind"))
    website_url: Mapped[str] = mapped_column(String(500))
    logo_path: Mapped[str | None] = mapped_column(String(500))
    active: Mapped[bool] = mapped_column(default=True)
    deactivated_at: Mapped[dt.datetime | None]
    #: An operator's override of the ``[sources]`` switch in the config file.
    #: NULL - the default - means "whatever the file says", so turning a source
    #: off from the Manage tab does not silently freeze every other source at
    #: whatever the file happened to say the day somebody first used the toggle.
    enabled: Mapped[bool | None] = mapped_column(default=None)
    #: What the plugin declares this source does when nothing is configured.
    #:
    #: Written by the fetcher, which is the only thing that knows what plugins
    #: exist, and read by the API, which cannot ask it. Without it the Manage
    #: tab reported a source as on because the config file was silent, while
    #: the fetcher was skipping it because its plugin declares itself off - the
    #: screen and the run disagreeing about the same source.
    default_enabled: Mapped[bool] = mapped_column(default=True)
    #: The plugin reads only part of this service's catalog (see
    #: ``SourceInfo.partial``). Written by the fetcher, shown by the web UI.
    partial: Mapped[bool] = mapped_column(default=False)
    #: When an operator asked for this source's catalog to be pulled in full.
    #:
    #: Switching a source on is a request for its titles, not merely permission
    #: to collect them tonight - and a source switched on at noon showing an
    #: empty catalog until 03:00 reads as broken rather than as scheduled. The
    #: API writes the time here and the fetcher clears it once it has run, the
    #: database being the only thing the two share.
    backfill_requested_at: Mapped[dt.datetime | None]

    availability: Mapped[list[Availability]] = relationship(
        back_populates="source",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Source {self.key!r} active={self.active}>"


class Availability(Base):
    """A title offered by a source, with its own lifecycle.

    ``is_current`` only flips to False after the title has been missing from two
    consecutive *successful* syncs of that source (``miss_count``), so a single
    flaky scrape never expires a catalog.
    """

    __tablename__ = "availability"
    __table_args__ = (
        UniqueConstraint("title_id", "source_id", "offer_type", name="uq_availability_offer"),
        Index("ix_availability_source_current", "source_id", "is_current"),
        Index("ix_availability_source_ref", "source_id", "source_ref"),
        Index("ix_availability_title_current", "title_id", "is_current"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id", ondelete="CASCADE"))
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))

    deep_link_url: Mapped[str | None] = mapped_column(String(1000))
    offer_type: Mapped[OfferType] = mapped_column(_enum(OfferType, "offer_type"))

    #: The source's own id for this listing, when it publishes one.
    #:
    #: What makes a listing the same listing tomorrow. A catalogue that names
    #: two different works identically - Disney+ lists both Beauty and the Beast
    #: films as "Beauty And The Beast", with no year - is otherwise matched by
    #: name alone, and both listings land on whichever title the matcher reaches
    #: first. The other is then never seen and retires as though it had left the
    #: service. Held here because "this source offers this title" is exactly
    #: what this row says, so the source's name for that offer belongs on it.
    source_ref: Mapped[str | None] = mapped_column(String(200))

    #: What the offer costs, in the currency's minor unit (1990 = 19.90 ILS) -
    #: integer, because money in a float rounds where nobody is looking. Only a
    #: rent/buy source sets it; subscription and free offers leave both columns
    #: NULL, and so does a source that publishes no price.
    price_minor: Mapped[int | None] = mapped_column(Integer)
    price_currency: Mapped[str | None] = mapped_column(String(3))

    is_current: Mapped[bool] = mapped_column(default=True)
    miss_count: Mapped[int] = mapped_column(default=0)
    first_seen: Mapped[dt.datetime] = mapped_column(default=utcnow)
    last_seen: Mapped[dt.datetime] = mapped_column(default=utcnow)
    gone_since: Mapped[dt.datetime | None]

    title: Mapped[Title] = relationship(back_populates="availability")
    source: Mapped[Source] = relationship(back_populates="availability")

    def __repr__(self) -> str:
        return (
            f"<Availability title={self.title_id} source={self.source_id} "
            f"current={self.is_current}>"
        )


class ExternalRating(Base):
    """One provider's score for one title.

    ``score_raw`` keeps the provider's own scale for display ("8.4/10", "92%");
    ``score_normalized`` is the 0-100 value aggregation works from.
    """

    __tablename__ = "external_ratings"
    __table_args__ = (
        UniqueConstraint("title_id", "provider", name="uq_rating_provider"),
        Index("ix_external_ratings_title", "title_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id", ondelete="CASCADE"))
    provider: Mapped[RatingProvider] = mapped_column(_enum(RatingProvider, "rating_provider"))

    score_raw: Mapped[float]
    score_normalized: Mapped[int]
    vote_count: Mapped[int | None]
    #: Always shown next to the score: a rating without its source is a rumour.
    url: Mapped[str | None] = mapped_column(String(1000))
    fetched_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    title: Mapped[Title] = relationship(back_populates="ratings")

    def __repr__(self) -> str:
        return f"<ExternalRating {self.provider} {self.score_raw} title={self.title_id}>"


class RatingProviderInfo(TimestampMixin, Base):
    """How a ratings provider presents itself, as its enricher declares it.

    Written by the fetcher, which is the only thing that knows what enrichers
    exist, and read by the API, which cannot ask one - the same arrangement as
    ``sources.default_enabled``, and for the same reason: the database is all
    the two processes share.

    Before this, the API carried a hand-kept map of provider names. It had to be
    edited to add a provider, it could disagree with the plugin that actually
    produced the scores, and it had nowhere to say the two things a chip needs
    beyond a name: that Tomatometer and Audience are one service rather than
    two, and what that service's mark looks like.
    """

    __tablename__ = "rating_providers"

    provider: Mapped[RatingProvider] = mapped_column(
        _enum(RatingProvider, "rating_provider"),
        primary_key=True,
    )
    #: What this particular score is called - "Tomatometer", "Audience".
    label: Mapped[str] = mapped_column(String(100))
    #: Providers sharing a group are one service, and read as one chip. Two
    #: figures from Rotten Tomatoes are two things it measured, not two
    #: opinions from two places, and showing them as separate chips made the
    #: page look like it had six raters when it has four.
    group_key: Mapped[str] = mapped_column(String(50))
    #: The service behind the group - "Rotten Tomatoes", "סרט".
    group_name: Mapped[str] = mapped_column(String(100))
    #: The group's mark, under the images root, when the plugin ships one.
    #: Null is an ordinary answer: the chip falls back to the name.
    logo_path: Mapped[str | None] = mapped_column(String(500))
    #: Where the service lives, for a chip whose score carries no link of its
    #: own. A rating without its source is a rumour.
    website_url: Mapped[str | None] = mapped_column(String(500))
    #: Order within the group. Critics before the crowd, because that is the
    #: order both sites print them in.
    position: Mapped[int] = mapped_column(default=0)

    def __repr__(self) -> str:
        return f"<RatingProviderInfo {self.provider} in {self.group_key!r}>"


class AggregateScore(Base):
    """The combined score for a title, plus how it was arrived at."""

    __tablename__ = "aggregate_scores"

    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    #: Null until enough providers agree to make an average meaningful.
    score: Mapped[int | None]
    #: Israeli providers only; shown alongside the global score for local content.
    score_israeli: Mapped[int | None]
    #: Every input and the weight it was given, so the UI can show its working.
    components: Mapped[dict[str, Any]] = mapped_column(default=dict)
    computed_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    title: Mapped[Title] = relationship(back_populates="aggregate")

    def __repr__(self) -> str:
        return f"<AggregateScore title={self.title_id} score={self.score}>"


class TmdbAlias(Base):
    """A TMDB id that turned out to be a second record of a title already held.

    TMDB carries the same work twice more often than one would like - a
    miniseries entered again under a different id, an anime split between its
    seasons - and the availability feed offers both ids every night. Merging the
    two titles is therefore not enough on its own: the next sync would see an id
    no title owns and faithfully recreate what was just merged.

    So the losing id is kept and pointed at the survivor. It is a fact about
    TMDB's catalog rather than about ours, which is why it lives beside the
    titles rather than inside one.
    """

    __tablename__ = "tmdb_aliases"

    #: Which namespace the id belongs to. Part of the key for the same reason it
    #: is on a title: TMDB numbers films and series separately, so an alias
    #: recorded for one would otherwise shadow the other's id.
    type: Mapped[TitleKind] = mapped_column(_enum(TitleKind, "title_kind"), primary_key=True)
    #: The id that is not the canonical one. Keyed with the type above: an id
    #: can only ever be an alias for one title of its own kind.
    tmdb_id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"),
        index=True,
    )
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    title: Mapped[Title] = relationship(back_populates="tmdb_aliases")

    def __repr__(self) -> str:
        return f"<TmdbAlias tmdb={self.tmdb_id} -> title={self.title_id}>"


class SeretTitle(Base):
    """One page of seret.co.il, as that page's own JSON-LD describes it.

    Seret publishes no working title search - its advertised ``SearchAction``,
    the real form POST and the site-wide search page all answer with a generic
    current-releases listing - so a title cannot be resolved to a page id on
    demand. What Seret does publish is a sitemap naming every page, and that is
    what this table is built from: the crawl reads each page once, and
    afterwards resolving a title is a local lookup rather than a request.

    The scores are kept here as well as in ``external_ratings``, which is not
    the duplication it looks like. The crawl has the page open anyway, so
    reading it again per title would be the same traffic twice over; and
    holding Seret's own numbers apart from the catalog's means re-indexing can
    correct them without every affected title having to fall due for
    enrichment first.
    """

    __tablename__ = "seret_index"
    __table_args__ = (Index("ix_seret_index_imdb_id", "imdb_id"),)

    #: Films and series are numbered separately on Seret - ``MID`` against
    #: ``SID``, at two different endpoints - so which numbering an id belongs
    #: to is part of the key rather than a property of the row.
    kind: Mapped[TitleKind] = mapped_column(_enum(TitleKind, "title_kind"), primary_key=True)
    seret_id: Mapped[int] = mapped_column(primary_key=True)

    name_he: Mapped[str | None] = mapped_column(String(500))
    #: Seret's ``alternateName``, which is the international title.
    name_en: Mapped[str | None] = mapped_column(String(500))
    #: From ``datePublished``, which on Seret is the *Israeli* release date and
    #: therefore trails the production year a catalog reports - "The Big Short"
    #: is 2015 upstream and 2016-01-28 here. Matching against it allows more
    #: slack than the catalog's own year comparisons do.
    year: Mapped[int | None]
    #: From ``sameAs``. Decisive about identity when present, and Seret only
    #: began publishing it on the newer pages.
    imdb_id: Mapped[str | None] = mapped_column(String(20))

    #: The audience score, on Seret's own 0-10 scale, and how many people voted.
    viewers_score: Mapped[float | None]
    viewers_votes: Mapped[int | None]
    #: "Seret Score", the site's composite editorial figure - the critic score -
    #: also 0-10.
    critics_score: Mapped[float | None]

    url: Mapped[str | None] = mapped_column(String(1000))
    #: When this page was last read, which is what the re-crawl works from: a
    #: row older than ``[seret] refresh_days`` is fetched again and every other
    #: row is skipped, so a second crawl costs almost nothing.
    indexed_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    #: A page that answered but carried no title node - a withdrawn id, or a
    #: layout change. Recorded rather than simply left out, so that the crawl
    #: stops paying for it on every subsequent run.
    unreadable: Mapped[bool] = mapped_column(default=False, server_default=false())

    def names(self) -> list[str]:
        """Every name this page gives the title, Hebrew first."""
        return [name for name in (self.name_he, self.name_en) if name]

    def __repr__(self) -> str:
        return f"<SeretTitle {self.kind} {self.seret_id} {self.name_he or self.name_en!r}>"


class EnrichAttempt(Base):
    """When a title was last put through the enrichers, and what came of it.

    Enrichment used to work out what was due from the ratings it had already
    written, which quietly meant "anything nobody has ever rated is due", and a
    title no provider carries is exactly that, permanently. The lowest-numbered
    such titles filled every batch and were asked about again the next night,
    for as long as that lasted - so the queue recorded successes and never
    learned from the failures.

    One row per title, rewritten on each attempt: the attempt is the fact worth
    keeping, not its history.
    """

    __tablename__ = "enrich_attempts"
    __table_args__ = (Index("ix_enrich_attempts_due_at", "due_at"),)

    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"),
        primary_key=True,
    )
    attempted_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    outcome: Mapped[EnrichOutcome] = mapped_column(_enum(EnrichOutcome, "enrich_outcome"))
    #: Consecutive attempts that produced no rating; back to zero on one that
    #: did. Each one earns a longer wait, so a title nobody will ever rate
    #: stops costing a slot every month.
    fruitless: Mapped[int] = mapped_column(default=0)
    #: Not to be attempted again before this.
    due_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    title: Mapped[Title] = relationship(back_populates="enrich_attempt")

    def __repr__(self) -> str:
        return f"<EnrichAttempt title={self.title_id} {self.outcome} due={self.due_at}>"


#: Length limits shared by the schema and the API's request validation, so the
#: two can never disagree about what a valid value is.
DISPLAY_NAME_MAX_LENGTH = 100
HANDLE_MAX_LENGTH = 30
#: A note's length as its author counts it: characters of text, whatever the
#: formatting (see eifo_core.notes).
NOTE_MAX_LENGTH = 10_000
#: The same note as stored, markup and all. Room for the text five times over,
#: which no real formatting comes near; it is only there so a row has a ceiling.
NOTE_STORED_MAX_LENGTH = 50_000
RATING_MIN = 1
RATING_MAX = 10


class User(Base):
    """An account.

    Identity is whatever the provider gave us and nothing more: no password to
    leak, and ``email`` is nullable because X does not always supply one and
    nothing here depends on having it.
    """

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("auth_provider", "auth_subject", name="uq_users_identity"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    auth_provider: Mapped[AuthProvider] = mapped_column(_enum(AuthProvider, "auth_provider"))
    auth_subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320))

    display_name: Mapped[str] = mapped_column(String(DISPLAY_NAME_MAX_LENGTH))
    #: Required before a profile can go public, and unique across accounts.
    handle: Mapped[str | None] = mapped_column(String(HANDLE_MAX_LENGTH), unique=True)
    avatar_url: Mapped[str | None] = mapped_column(String(1000))
    #: Private by default. Going public is an explicit, informed choice (S7).
    is_public: Mapped[bool] = mapped_column(default=False)
    #: Source ids behind the "my services" filter preset.
    my_source_ids: Mapped[list[Any]] = mapped_column(default=list)

    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    last_login_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    #: Daily chat turns this member may take: null means the default, 0 blocks.
    chat_quota_override: Mapped[int | None] = mapped_column(Integer)
    #: The notice key of the chat profile whose first-use notice they have seen.
    chat_notice_key: Mapped[str | None] = mapped_column(String(200))

    chat_conversations: Mapped[list[ChatConversation]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    chat_usage_days: Mapped[list[ChatUsageDay]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    api_tokens: Mapped[list[ApiToken]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    items: Mapped[list[UserItem]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<User {self.id} {self.auth_provider}:{self.auth_subject}>"


def normalised_email(email: str) -> str:
    """The stored form of an address: trimmed and casefolded.

    One place, because two would eventually be two different answers - and the
    consequence of disagreeing is somebody who was invited being turned away,
    or worse, somebody who was removed still getting in. Providers are
    inconsistent about the case they present, and nobody typing an address into
    an invite form thinks about it at all.

    Casefold rather than lower: it is the one that handles the scripts a
    catalog in two languages will eventually be handed.
    """
    return email.strip().casefold()


class Member(TimestampMixin, Base):
    """An address that is allowed to sign in.

    An allowlist, not an account. A row here exists before its person ever
    arrives and survives them deleting their account, because it is a decision
    somebody made about who may come in - not a record of who has.

    Sign-in used to be open to anyone with a Google account: whoever completed
    the flow got a ``users`` row, and only the Manage tab was gated. That is the
    right shape for a public instance and the wrong one for a private catalog,
    which is what most of these are.

    Keyed on the address, casefolded, because that is what the identity provider
    vouches for and the only thing known about somebody who has not arrived yet.
    Providers are inconsistent about case and nobody typing an address into a
    form thinks about it, so it is normalised on the way in
    (:func:`normalised_email`) rather than compared loosely on the way out.
    """

    __tablename__ = "members"

    email: Mapped[str] = mapped_column(String(320), primary_key=True)
    role: Mapped[MemberRole] = mapped_column(
        _enum(MemberRole, "member_role"),
        default=MemberRole.MEMBER,
    )
    #: Who let them in, for a list that has to be answerable to somebody. Null
    #: for the rows the upgrade wrote for people who were already here.
    invited_by: Mapped[str | None] = mapped_column(String(320))
    #: Which chat model tier they get (``ChatTier`` value). Null is the free tier.
    chat_tier: Mapped[str | None] = mapped_column(String(16))

    def __repr__(self) -> str:
        return f"<Member {self.email!r} {self.role}>"


class ApiToken(Base):
    """A token that stands in for a session, for things that are not browsers.

    The same shape as :class:`UserSession` and for the same reasons: a row
    rather than a self-contained token, so revoking one takes effect on the next
    request, and only the SHA-256 of the value is kept, so a copy of this table
    cannot be replayed as a login.

    Unlike a session it is named and long-lived, because the point is to paste
    it into something once and forget it. ``last_used_at`` is the answer to "is
    this one still doing anything, or can I revoke it".
    """

    __tablename__ = "api_tokens"
    __table_args__ = (Index("ix_api_tokens_user", "user_id"),)

    #: Hex SHA-256 of the token that was shown once; the token is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    #: What it is for, in the owner's words. The only way to tell two apart:
    #: the token itself is unreadable after the moment it was created.
    name: Mapped[str] = mapped_column(String(100))
    #: What it may do. Every token issued before scopes existed is ``full``,
    #: which is what they could already do.
    scope: Mapped[TokenScope] = mapped_column(
        _enum(TokenScope, "token_scope"),
        default=TokenScope.FULL,
        server_default=TokenScope.FULL.value,
    )

    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    #: Null until it is used. Never updated more than once a minute: a token is
    #: read on every request, and a write per read would be a poor trade for a
    #: timestamp nobody reads to the second.
    last_used_at: Mapped[dt.datetime | None]
    #: The app this token was issued to through "Sign in with Eifo", or null
    #: for one a member made in Settings. An issued token is short-lived and
    #: belongs to the connection: revoking the app takes its tokens with it.
    client_id: Mapped[str | None] = mapped_column(
        ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), index=True
    )
    #: When it stops working. Null for a token made in Settings, which lasts
    #: until it is revoked; an hour for one issued to an app.
    expires_at: Mapped[dt.datetime | None]

    user: Mapped[User] = relationship(back_populates="api_tokens")

    def __repr__(self) -> str:
        return f"<ApiToken {self.name!r} user={self.user_id}>"


class OAuthClient(Base):
    """An app that registered to ask members for access ("Sign in with Eifo").

    Registering grants nothing: it lets the app send a member to the consent
    page, and only a member's approval produces a token. Any MCP client may
    register (dynamic client registration, RFC 7591); one nobody ever approves
    is pruned.
    """

    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    #: The registration as the app sent it and the server completed it - the
    #: shape the OAuth library reads back. Its redirect addresses are checked
    #: at registration: https, or plain http to this machine only.
    info: Mapped[dict[str, Any]]
    #: What the app calls itself. Its own claim, which is why the consent page
    #: shows where it sends you back as well.
    client_name: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    #: Last time a member approved it or it refreshed a token. Null for an app
    #: no member ever approved - the ones pruned.
    last_used_at: Mapped[dt.datetime | None]

    def __repr__(self) -> str:
        return f"<OAuthClient {self.client_id} {self.client_name!r}>"


class OAuthCode(Base):
    """A one-time code, handed to an app when a member approves it.

    Lives minutes, is spent on first use, and is only good together with the
    PKCE verifier the app kept to itself. Stored as a hash.
    """

    __tablename__ = "oauth_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(
        ForeignKey("oauth_clients.client_id", ondelete="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(String(2000))
    redirect_uri_provided_explicitly: Mapped[bool]
    code_challenge: Mapped[str] = mapped_column(String(200))
    scopes: Mapped[list[Any]] = mapped_column(default=list)
    resource: Mapped[str | None] = mapped_column(String(2000))
    expires_at: Mapped[dt.datetime]


class OAuthRefreshToken(Base):
    """What an app trades for a fresh access token, for thirty days.

    Rotated on every use: the old one is marked used and a new one issued. A
    used one presented again means two parties hold it - one of them a thief -
    and the whole connection is revoked. Stored as a hash.
    """

    __tablename__ = "oauth_refresh_tokens"
    __table_args__ = (Index("ix_oauth_refresh_user_client", "user_id", "client_id"),)

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(
        ForeignKey("oauth_clients.client_id", ondelete="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    scopes: Mapped[list[Any]] = mapped_column(default=list)
    resource: Mapped[str | None] = mapped_column(String(2000))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[dt.datetime]
    #: When it was traded in. A used token is kept until it expires so a
    #: second use can be recognised as theft rather than as a stranger.
    used_at: Mapped[dt.datetime | None]


class UserSession(Base):
    """A logged-in browser.

    Sessions are server-side rather than self-contained tokens precisely so that
    logging out and deleting an account revoke access immediately instead of
    when some signed token happens to expire. Only the SHA-256 of the cookie
    value is stored: a database copy cannot be replayed as a login.
    """

    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_expires_at", "expires_at"),)

    #: Hex SHA-256 of the token held by the cookie; the token itself is never stored.
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))

    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[dt.datetime]
    last_used_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    user: Mapped[User] = relationship(back_populates="sessions")

    def __repr__(self) -> str:
        return f"<UserSession user={self.user_id} expires={self.expires_at}>"


class UserItem(Base):
    """What one user has to say about one title.

    The two lists are separate flags rather than one status, because they are
    not opposites: something watched and worth watching again belongs on both,
    and a single column made that unsayable. Both false is the ordinary case -
    rating or noting a title without filing it anywhere is a real thing people
    do, and so is being in neither list.
    """

    __tablename__ = "user_items"
    __table_args__ = (
        UniqueConstraint("user_id", "title_id", name="uq_user_item"),
        CheckConstraint(
            f"rating IS NULL OR (rating >= {RATING_MIN} AND rating <= {RATING_MAX})",
            name="ck_user_items_rating_range",
        ),
        CheckConstraint(
            f"note IS NULL OR length(note) <= {NOTE_STORED_MAX_LENGTH}",
            name="ck_user_items_note_length",
        ),
        # One index per list: the two are queried separately, and a title can
        # be in both, so there is no single column to sort them under.
        Index("ix_user_items_user_watched", "user_id", "watched"),
        Index("ix_user_items_user_want", "user_id", "want_to_watch"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id", ondelete="CASCADE"))

    want_to_watch: Mapped[bool] = mapped_column(default=False, server_default=false())
    watched: Mapped[bool] = mapped_column(default=False, server_default=false())
    rating: Mapped[int | None]
    #: Private always, including on a public profile - a memo, not a review.
    #: HTML, and only ever the HTML eifo_core.notes writes.
    note: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="items")

    @property
    def is_empty(self) -> bool:
        """Whether nothing is left worth keeping a row for."""
        return not self.want_to_watch and not self.watched and self.rating is None and not self.note

    def __repr__(self) -> str:
        lists = " ".join(
            name
            for name, on in (("want_to_watch", self.want_to_watch), ("watched", self.watched))
            if on
        )
        return f"<UserItem user={self.user_id} title={self.title_id} {lists or '-'}>"


class FetchRun(Base):
    """One fetcher run - the whole observability story, no external stack."""

    __tablename__ = "fetch_runs"
    __table_args__ = (Index("ix_fetch_runs_source_started", "source_key", "started_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_key: Mapped[str | None] = mapped_column(String(50))
    phase: Mapped[FetchPhase] = mapped_column(_enum(FetchPhase, "fetch_phase"))
    started_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[dt.datetime | None]
    status: Mapped[FetchStatus] = mapped_column(_enum(FetchStatus, "fetch_status"))
    stats: Mapped[dict[str, Any]] = mapped_column(default=dict)
    #: What the run said while it ran. Until this existed the only record of a
    #: failed night was on the stderr of a process nobody was watching, so the
    #: answer to "why did mako return nothing" was "run it again and watch".
    #: Truncated to the tail (``eifo_fetcher.runs.RunLogCapture``) - the end of
    #: a run is the part that explains it.
    log: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"<FetchRun {self.phase} {self.source_key} {self.status}>"


class MatchReview(Base):
    """A source item the matcher could not confidently resolve to a title.

    Until somebody rules, the item is not in the catalog at all: no title, no
    availability, nothing to search for. That is the cost of parking one, and
    the reason the band that parks them is narrow.
    """

    __tablename__ = "match_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_key: Mapped[str] = mapped_column(String(50))
    raw_payload: Mapped[dict[str, Any]]
    candidates: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    resolved_at: Mapped[dt.datetime | None]
    resolved_title_id: Mapped[int | None] = mapped_column(
        ForeignKey("titles.id", ondelete="SET NULL")
    )
    #: What was decided. Null while the item is still waiting. Kept alongside
    #: ``resolved_title_id`` rather than inferred from it, because "not that
    #: title, but a real one" and "not a title at all" are different rulings and
    #: an absent id cannot say which.
    decision: Mapped[MatchDecision | None] = mapped_column(
        _enum(MatchDecision, "match_decision"),
        default=None,
    )

    def __repr__(self) -> str:
        resolved = self.resolved_at is not None
        return f"<MatchReview {self.id} {self.source_key!r} resolved={resolved}>"


class FeatureToggle(Base):
    """A feature toggle managed through mifal's ``/__mifal/`` contract.

    ``state`` is ``off``, ``testers`` or ``on``; a name that is not here
    evaluates as off. See docs/toggles.md.
    """

    __tablename__ = "feature_toggles"
    __table_args__ = (
        CheckConstraint("state IN ('off', 'testers', 'on')", name="ck_feature_toggles_state"),
    )

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    state: Mapped[str] = mapped_column(String(16), default="off", server_default="off")
    ticket: Mapped[int | None] = mapped_column(Integer)
    pr: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    changed_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    changed_by: Mapped[str] = mapped_column(String(100), default="", server_default="")

    def __repr__(self) -> str:
        return f"<FeatureToggle {self.name!r} {self.state}>"


class FeatureToggleHistory(Base):
    """One change to a toggle; ``from_state`` is null for its creation."""

    __tablename__ = "feature_toggle_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(
        String(100),
        ForeignKey("feature_toggles.name", ondelete="CASCADE"),
        index=True,
    )
    at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    by: Mapped[str] = mapped_column(String(100), default="", server_default="")
    from_state: Mapped[str | None] = mapped_column(String(16))
    to_state: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")


class ChatConversation(Base):
    """One member's conversation with the assistant.

    Private to its member and deleted 30 days after its last turn, or with the
    account. ``locked`` stops further turns without deleting anything.
    """

    __tablename__ = "chat_conversations"
    __table_args__ = (
        Index("ix_chat_conversations_user_last_turn", "user_id", "last_turn_at"),
        Index("ix_chat_conversations_last_turn", "last_turn_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    last_turn_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    title: Mapped[str] = mapped_column(String(200), default="", server_default="")
    locked: Mapped[bool] = mapped_column(default=False, server_default=false())

    user: Mapped[User] = relationship(back_populates="chat_conversations")
    turns: Mapped[list[ChatTurn]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ChatTurn.id",
    )

    def __repr__(self) -> str:
        return f"<ChatConversation {self.id} user={self.user_id}>"


class ChatTurn(Base):
    """One message and its reply, with what it cost and how long it took."""

    __tablename__ = "chat_turns"
    __table_args__ = (
        Index("ix_chat_turns_conversation", "conversation_id"),
        Index("ix_chat_turns_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("chat_conversations.id", ondelete="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    reply: Mapped[str] = mapped_column(Text, default="", server_default="")
    #: Tool names and their arguments, in call order.
    tool_calls: Mapped[list[Any]] = mapped_column(JSON, default=list)
    #: Title ids the reply put in front of the member.
    result_ids: Mapped[list[Any]] = mapped_column(JSON, default=list)
    outcome: Mapped[str] = mapped_column(String(32), default="", server_default="")
    profile_key: Mapped[str] = mapped_column(String(64), default="", server_default="")

    ms_first_cards: Mapped[int | None] = mapped_column(Integer)
    ms_done: Mapped[int | None] = mapped_column(Integer)
    ms_queued: Mapped[int | None] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_micro_usd: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    feedback: Mapped[str | None] = mapped_column(String(16))
    #: The turn's debug trace; written only for an admin with the debug toggle on.
    debug: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    conversation: Mapped[ChatConversation] = relationship(back_populates="turns")

    def __repr__(self) -> str:
        return f"<ChatTurn {self.id} conversation={self.conversation_id} {self.outcome!r}>"


class ChatUsageDay(Base):
    """What one member used on one day (a date in Asia/Jerusalem)."""

    __tablename__ = "chat_usage_days"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    turns: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    declines: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_micro_usd: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    def __repr__(self) -> str:
        return f"<ChatUsageDay user={self.user_id} {self.day} turns={self.turns}>"


class FeatureTester(Base):
    """An address on the testers allowlist: where a ``testers`` toggle is on."""

    __tablename__ = "feature_testers"

    ip: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(200), default="", server_default="")
