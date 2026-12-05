"""Enumerations shared by the schema, the fetcher plugins and the API."""

from enum import StrEnum


class TitleKind(StrEnum):
    """What a canonical title is."""

    MOVIE = "movie"
    SERIES = "series"


class SourceKind(StrEnum):
    """How a source charges for access - drives grouping in the UI."""

    SUBSCRIPTION = "subscription"
    FREE = "free"
    RENT_BUY = "rent_buy"


class OfferType(StrEnum):
    """How a specific title is offered by a source."""

    STREAM = "stream"
    RENT = "rent"
    BUY = "buy"
    FREE = "free"


class CreditRole(StrEnum):
    """How a person contributed to a title.

    Deliberately short: these are the credits a viewer scans before deciding
    what to watch, not a full crew list.
    """

    DIRECTOR = "director"
    CINEMATOGRAPHER = "cinematographer"
    CAST = "cast"


class RatingProvider(StrEnum):
    """Where a score came from.

    Adding a member is half of adding a ratings provider; the other half is a
    weight in ``[scores.weights]`` (docs.internal/06-enrichment.md).
    """

    IMDB = "imdb"
    TMDB = "tmdb"
    RT_CRITICS = "rt_critics"
    RT_AUDIENCE = "rt_audience"
    SERET_CRITICS = "seret_critics"
    SERET_VIEWERS = "seret_viewers"
    EDB = "edb"
    SRATIM = "sratim"
    TIMEOUT_TLV = "timeout_tlv"

    @property
    def is_israeli(self) -> bool:
        """Whether this provider feeds the separate Israeli aggregate."""
        return self in _ISRAELI_PROVIDERS


_ISRAELI_PROVIDERS = frozenset(
    {
        RatingProvider.SERET_CRITICS,
        RatingProvider.SERET_VIEWERS,
        RatingProvider.EDB,
        RatingProvider.SRATIM,
        RatingProvider.TIMEOUT_TLV,
    }
)


class AuthProvider(StrEnum):
    """Where an account's identity comes from.

    Accounts are keyed on ``(provider, subject)`` and never linked across
    providers: signing in with Google and with X gives two separate accounts
    even for the same person (docs.internal/09-auth-privacy.md).
    """

    GOOGLE = "google"
    X = "x"


class MemberRole(StrEnum):
    """What an invited address may do once it signs in.

    Two roles and no more. A third would need a reason, and "can see the
    catalog" against "can change what the catalog collects" is the only line
    this instance has ever drawn.
    """

    MEMBER = "member"
    ADMIN = "admin"


class ChatTier(StrEnum):
    """Which chat model a member gets; a member with no tier is ``FREE``.

    Not a role: it says nothing about what the member may change, only which
    model answers them. ``[chat.tiers]`` maps each tier to a profile.
    """

    FREE = "free"
    PAID = "paid"


class ItemStatus(StrEnum):
    """The name of one of a user's lists.

    Not a state a title is *in*: the two lists are independent flags on the
    entry, and a title can sit in both - something seen and worth seeing again
    is not a contradiction. This enum only names which list is being asked
    about, which is all a filter needs.
    """

    WATCHED = "watched"
    WANT_TO_WATCH = "want_to_watch"


class FetchPhase(StrEnum):
    """Which fetcher phase a run belongs to."""

    SYNC = "sync"
    ENRICH = "enrich"
    IMAGES = "images"


class FetchStatus(StrEnum):
    """Outcome of a fetcher run.

    ``ABORTED_SUSPICIOUS`` is the guard against layout changes: a sync that
    returns far fewer items than the previous successful run is assumed broken
    rather than treated as a mass catalog removal, so no sweep happens.
    """

    #: Still going. Written when the phase starts, so a run that never reaches
    #: an ending is distinguishable from a night when nothing was scheduled.
    RUNNING = "running"
    OK = "ok"
    FAILED = "failed"
    ABORTED_SUSPICIOUS = "aborted_suspicious"
    #: Found still RUNNING by a later fetcher: the process that opened it died
    #: without saying how it went. An OOM, a power cut, a closed laptop.
    CRASHED = "crashed"


class MatchDecision(StrEnum):
    """What somebody decided about an item the matcher could not place.

    Three answers, because the queue holds three kinds of thing: a listing of a
    title already in the catalog under another name, a title genuinely not in it
    yet, and content that is not a title at all - a trailer, a promo, a daily
    Olympics recap. Only the third needs a word of its own; without it the only
    way to say "not the suggested match" was to say "so make it a title", and
    the catalog filled up with sing-alongs.
    """

    #: The suggested candidate was right; the offer belongs to that title.
    ATTACHED = "attached"
    #: Not the candidate, but a real title. It gets one of its own.
    CREATED = "created"
    #: Not catalog content. Never offer it again.
    DISMISSED = "dismissed"


class EnrichOutcome(StrEnum):
    """What came of putting one title through the enrichers.

    The distinction that matters is between the three ways of coming back
    empty-handed, because they deserve different waits. ``NO_MATCH`` is "we do
    not know which title this is" - no provider can be asked until matching
    improves. ``NO_DATA`` is "we know exactly which title this is, and nobody
    has rated it" - true of most of a catalog this local, and worth asking
    again only occasionally. ``ERROR`` is the provider's problem, not the
    title's, so it is the one worth retrying soon.
    """

    OK = "ok"
    NO_DATA = "no_data"
    NO_MATCH = "no_match"
    ERROR = "error"


class TokenScope(StrEnum):
    """What an API token may do on its owner's behalf.

    A token used to carry everything its owner could do, which is right for
    the fetcher - it is an administrator's, and it writes the catalog - and
    wrong for a token pasted into an AI assistant's configuration, where an
    administrator's token would hand the assistant the Manage tab. The narrow
    scopes are an allow-list, enforced where a token is resolved
    (``eifo_api.scopes``), and a scoped token is never an administrator.
    """

    #: Everything the owner can do. What every token was before scopes, and
    #: still the only kind that can feed the catalog.
    FULL = "full"
    #: The catalog, and the owner's own lists - looking only.
    READ = "read"
    #: As ``read``, and may change the owner's own lists and ratings.
    LISTS = "lists"
