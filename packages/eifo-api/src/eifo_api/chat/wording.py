"""The words the server writes itself, in Hebrew and English.

In slow mode the model only turns a sentence into tool calls; the heading above
the cards and the "why" line under it are written here, from the call's
arguments and from data. Nothing in this module is model output, so it cannot
hallucinate, and every string is a template in a table keyed by language.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

Lang = Literal["en", "he"]

LISTING_TOOLS: tuple[str, ...] = ("search_titles", "similar_to", "recommendations", "whats_new")
#: The listing tools whose next page can be fetched without the model.
PAGED_TOOLS: tuple[str, ...] = ("search_titles",)

#: The sentence the model is told to reply with outside its scope, per language.
DECLINES: dict[Lang, str] = {
    "en": "I can only help you find something to watch on Eifo.",
    "he": "אפשר לשאול אותי רק על מה לראות באיפה.",
}

#: Words around the decline sentence that still count as "near" (a longer text is no_tool).
NEAR_DECLINE_CHARS = 200

_QUOTES = "\"'\u201c\u201d\u201e\u2018\u2019\u05f4\u05f3`\u00ab\u00bb"
_NIQQUD = re.compile("[֑-ׇ]")
_NOT_WORD = re.compile(r"[^\w\s]", re.UNICODE)


def normalise_decline(text: str) -> str:
    """Text reduced for comparing: no quotes, punctuation, niqqud or case, one space."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    for quote in _QUOTES:
        folded = folded.replace(quote, " ")
    folded = _NIQQUD.sub("", folded)
    folded = _NOT_WORD.sub(" ", folded)
    return " ".join(folded.split())


def decline_match(text: str) -> Literal["exact", "near"] | None:
    """Is this the decline sentence: word for word, or with a few words around it."""
    bare = text.strip().strip(_QUOTES + " ")
    if any(bare == sentence for sentence in DECLINES.values()):
        return "exact"
    have = normalise_decline(text)
    for sentence in DECLINES.values():
        want = normalise_decline(sentence)
        if want in have and len(have) - len(want) <= NEAR_DECLINE_CHARS:
            return "near"
    return None


_GREETINGS = frozenset(
    {
        "hi", "hello", "hey", "yo", "howdy", "greetings", "good", "morning", "evening",
        "afternoon", "there", "all", "everyone", "again", "sup", "whats", "up",
        "שלום", "היי", "הי", "הלו", "אהלן", "בוקר", "טוב", "ערב", "צהריים", "מה",
        "קורה", "נשמע", "שלומך", "אהלה", "לילה",
    }
)  # fmt: skip


def is_greeting(text: str) -> bool:
    """A short text made only of greeting words, and no question."""
    if "?" in text or "\uff1f" in text:
        return False
    words = normalise_decline(text).split()
    return 0 < len(words) <= 4 and all(word in _GREETINGS for word in words)


#: Where a catalog filter lives in the web app.
CATALOG_PATH = "/#/"


def normalise_lang(value: str | None) -> Lang:
    """``he`` or ``en`` from a language tag or an ``Accept-Language`` header."""
    if value and value.strip().lower().startswith(("he", "iw")):
        return "he"
    return "en"


#: What the status line says while a tool runs.
STATUS_LABELS: dict[Lang, dict[str, str]] = {
    "en": {
        "search_titles": "Searching the catalog",
        "find": "Looking up a name",
        "similar_to": "Finding similar titles",
        "recommendations": "Choosing picks for you",
        "taste_profile": "Reading your taste",
        "whats_new": "Checking what's new",
    },
    "he": {
        "search_titles": "מחפש בקטלוג",
        "find": "מחפש שם",
        "similar_to": "מחפש כותרים דומים",
        "recommendations": "בוחר המלצות בשבילך",
        "taste_profile": "קורא את הטעם שלך",
        "whats_new": "בודק מה חדש",
    },
}

#: Server-written notices, for turns that end without a normal answer.
NOTICES: dict[Lang, dict[str, str]] = {
    "en": {
        "slow": "That took too long, so this is what I have so far.",
        "empty": "I couldn't turn that into a search. Try saying what you'd like to watch.",
        "greeting": "What would you like to watch?",
        "not_found": "I didn't find '{query}' in the catalog. Try the name in English.",
    },
    "he": {
        "slow": "זה לקח יותר מדי זמן, אז זה מה שיש לי עד עכשיו.",
        "empty": "לא הצלחתי להפוך את זה לחיפוש. נסו לומר מה בא לכם לראות.",
        "greeting": "מה בא לכם לראות?",
        "not_found": "לא מצאתי את '{query}' בקטלוג. נסו את השם באנגלית.",
    },
}

#: The longest query echoed back in the not-found notice.
_QUERY_ECHO_CHARS = 60


def not_found_notice(lang: Lang, query: str) -> str:
    """The notice for a name the catalog does not know, naming ``query``.

    The query is the member's own text echoed back, so it is flattened to one
    line, stripped of the ``[[`` that marks a title link, and cut short.
    """
    flat = " ".join(query.replace("[[", "").replace("]]", "").replace("'", "").split())
    if len(flat) > _QUERY_ECHO_CHARS:
        flat = flat[: _QUERY_ECHO_CHARS - 1].rstrip() + "…"
    return NOTICES[lang]["not_found"].format(query=flat)


#: The first-use notice when the profile brings none. ``{provider}`` is filled in.
_NOTICE_LOCAL: dict[Lang, str] = {
    "en": (
        "Your messages are handled by a model that runs on Eifo's own server and are not "
        "sent to any outside company. Conversations are kept for 30 days, only for you, "
        "and you can delete them at any time."
    ),
    "he": (
        "ההודעות שלכם מטופלות במודל שרץ על השרת של איפה ולא נשלחות לאף חברה חיצונית. "
        "שיחות נשמרות 30 יום, רק בשבילכם, ואפשר למחוק אותן בכל עת."
    ),
}
_NOTICE_PROVIDER: dict[Lang, str] = {
    "en": (
        "Your messages are sent to {provider}, which runs the model that answers. "
        "Conversations are kept on Eifo for 30 days, only for you, "
        "and you can delete them at any time."
    ),
    "he": (
        "ההודעות שלכם נשלחות אל {provider}, שמפעילה את המודל שעונה. "
        "שיחות נשמרות באיפה 30 יום, רק בשבילכם, ואפשר למחוק אותן בכל עת."
    ),
}


def notice_text(profile: Any, lang: Lang) -> str:
    """The first-use notice for ``profile`` in ``lang``.

    The profile's own text wins; otherwise a default that says where messages go:
    nowhere outside Eifo's server for a local model, or to ``profile.provider``.
    """
    own = getattr(profile, "notice_he" if lang == "he" else "notice_en", "")
    if isinstance(own, str) and own.strip():
        return own.strip()
    provider = getattr(profile, "provider", "")
    if isinstance(provider, str) and provider.strip():
        return _NOTICE_PROVIDER[lang].format(provider=provider.strip())
    return _NOTICE_LOCAL[lang]


def status_label(tool: str, lang: Lang) -> str:
    return STATUS_LABELS[lang].get(tool, STATUS_LABELS[lang]["search_titles"])


# --- names ---------------------------------------------------------------

#: Genre -> (English plural, Hebrew plural), for the common set.
_GENRE_PLURALS: dict[str, tuple[str, str]] = {
    "comedy": ("Comedies", "קומדיות"),
    "drama": ("Dramas", "דרמות"),
    "thriller": ("Thrillers", "סרטי מתח"),
    "horror": ("Horror titles", "סרטי אימה"),
    "action": ("Action titles", "סרטי אקשן"),
    "documentary": ("Documentaries", "סרטי תעודה"),
    "animation": ("Animated titles", "סרטי אנימציה"),
    "romance": ("Romances", "סרטי רומנטיקה"),
    "crime": ("Crime titles", "סרטי פשע"),
    "science fiction": ("Sci-fi titles", "סרטי מדע בדיוני"),
    "fantasy": ("Fantasies", "סרטי פנטזיה"),
    "family": ("Family titles", "סרטי משפחה"),
    "mystery": ("Mysteries", "סרטי מסתורין"),
    "war": ("War titles", "סרטי מלחמה"),
    "history": ("History titles", "סרטי היסטוריה"),
    "music": ("Music titles", "סרטי מוזיקה"),
    "adventure": ("Adventures", "סרטי הרפתקאות"),
}
#: Hebrew genre names the catalog may use, folded to the keys above.
_GENRE_ALIASES: dict[str, str] = {
    "קומדיה": "comedy",
    "דרמה": "drama",
    "מתח": "thriller",
    "אימה": "horror",
    "אקשן": "action",
    "תיעודי": "documentary",
    "אנימציה": "animation",
    "רומנטיקה": "romance",
    "פשע": "crime",
    "מדע בדיוני": "science fiction",
    "sci-fi": "science fiction",
    "פנטזיה": "fantasy",
    "משפחה": "family",
    "מסתורין": "mystery",
    "מלחמה": "war",
    "היסטוריה": "history",
    "מוזיקה": "music",
    "הרפתקאות": "adventure",
}
#: Singular adjective forms, used when a type is named ("Comedy movies").
_GENRE_ADJECTIVES_HE: dict[str, str] = {
    "comedy": "קומדיה",
    "drama": "דרמה",
    "thriller": "מתח",
    "horror": "אימה",
    "action": "אקשן",
    "documentary": "תעודה",
    "animation": "אנימציה",
    "romance": "רומנטיקה",
    "crime": "פשע",
    "science fiction": "מדע בדיוני",
    "fantasy": "פנטזיה",
    "family": "משפחה",
    "mystery": "מסתורין",
    "war": "מלחמה",
    "history": "היסטוריה",
    "music": "מוזיקה",
    "adventure": "הרפתקאות",
}


def _genre_key(name: str) -> str | None:
    folded = name.strip().casefold()
    if folded in _GENRE_PLURALS:
        return folded
    return _GENRE_ALIASES.get(folded)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, Sequence):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _join(items: Sequence[str], lang: Lang) -> str:
    if len(items) <= 1:
        return "".join(items)
    last = " and " if lang == "en" else " \u05d5"
    return ", ".join(items[:-1]) + last + items[-1]


def _he_prefixed(letter: str, name: str) -> str:
    """Attach a Hebrew one-letter preposition: plain before a Hebrew name, with a
    hyphen before a Latin one ("ל-Fauda"), so the Latin text does not fuse."""
    first = name[:1]
    if "\u05d0" <= first <= "\u05ea":
        return letter + name
    return f"{letter}-{name}"


def _service_names(args: Mapping[str, Any]) -> list[str]:
    return _strings(args.get("services"))


def _is_mine(names: Sequence[str]) -> bool:
    return len(names) == 1 and names[0].strip().casefold() == "mine"


def _services_phrase(args: Mapping[str, Any], lang: Lang) -> str:
    names = _service_names(args)
    if not names:
        return ""
    if _is_mine(names):
        return "on your services" if lang == "en" else "בשירותים שלך"
    if lang == "en":
        return "on " + _join(names, "en")
    return _join([_he_prefixed("ב", n) for n in names], "he")


def _hours(minutes: int, lang: Lang) -> str:
    """ "under two hours" / "עד שעתיים" for a longest running time."""
    if lang == "en":
        words = {60: "an hour", 120: "two hours", 180: "three hours"}
        if minutes in words:
            return f"under {words[minutes]}"
        if minutes % 60 == 0:
            return f"under {minutes // 60} hours"
        return f"under {minutes} minutes"
    he_words = {60: "שעה", 120: "שעתיים", 180: "שלוש שעות"}
    if minutes in he_words:
        return f"עד {he_words[minutes]}"
    if minutes % 60 == 0:
        return f"עד {minutes // 60} שעות"
    return f"עד {minutes} דקות"


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _year_phrase(args: Mapping[str, Any], lang: Lang) -> str:
    start, end = _int(args.get("year_from")), _int(args.get("year_to"))
    if start and end:
        return f"from {start} to {end}" if lang == "en" else f"מ-{start} עד {end}"
    if start:
        return f"from {start}" if lang == "en" else f"מ-{start}"
    if end:
        return f"up to {end}" if lang == "en" else f"עד {end}"
    return ""


def _noun(args: Mapping[str, Any], lang: Lang) -> str:
    """ "Comedies", "Comedy movies", "Series", "Titles"."""
    kind = args.get("type")
    genres = _strings(args.get("genres"))
    keys = [_genre_key(g) for g in genres]
    if lang == "en":
        thing = {"movie": "movies", "series": "series"}.get(str(kind), "")
        if genres and not thing:
            plurals = [
                _GENRE_PLURALS[k][0] if k else f"{g} titles"
                for g, k in zip(genres, keys, strict=True)
            ]
            return _join(plurals, "en")
        if genres:
            singles = [_singular_en(g, k) for g, k in zip(genres, keys, strict=True)]
            return f"{_join(singles, 'en')} {thing}"
        return thing.capitalize() if thing else "Titles"
    thing = {"movie": "סרטים", "series": "סדרות"}.get(str(kind), "")
    if genres and not thing:
        plurals = [
            _GENRE_PLURALS[k][1] if k else f"כותרים מסוג {g}"
            for g, k in zip(genres, keys, strict=True)
        ]
        return _join(plurals, "he")
    if genres:
        adjectives = [
            _GENRE_ADJECTIVES_HE[k] if k else g for g, k in zip(genres, keys, strict=True)
        ]
        return f"{thing} {_join(adjectives, 'he')}"
    return thing or "כותרים"


def _singular_en(name: str, key: str | None) -> str:
    if key is None:
        return name.strip().title()
    return {"science fiction": "Sci-fi"}.get(key, key.title())


# --- the heading ------------------------------------------------------------


def _extras(args: Mapping[str, Any], lang: Lang, person: str | None) -> list[str]:
    parts: list[str] = []
    minutes = _int(args.get("max_minutes"))
    if minutes:
        parts.append(_hours(minutes, lang))
    year = _year_phrase(args, lang)
    if year:
        parts.append(year)
    score = _int(args.get("min_score"))
    if score:
        parts.append(f"scored {score}+" if lang == "en" else f"בציון {score}+")
    if args.get("person_id") is not None or args.get("person"):
        who = person or ("that person" if lang == "en" else "האדם הזה")
        directed = args.get("person_role") == "director"
        if lang == "en":
            parts.append(f"{'directed by' if directed else 'with'} {who}")
        else:
            parts.append(f"{'בבימוי' if directed else 'עם'} {who}")
    query = args.get("query")
    if isinstance(query, str) and query.strip():
        parts.append(
            f"matching “{query.strip()}”" if lang == "en" else f"התואמים “{query.strip()}”"
        )
    if args.get("skip") in ("listed", "watched"):
        parts.append("you haven't seen" if lang == "en" else "שעוד לא ראית")
    return parts


def heading(
    tool: str,
    args: Mapping[str, Any],
    lang: Lang,
    *,
    seed_title: str | None = None,
    person: str | None = None,
) -> str:
    """The line above the cards, from what was asked. ``seed_title`` names the
    title ``similar_to`` started from; ``person`` the one ``person_id`` means."""
    services = _services_phrase(args, lang)
    if tool == "similar_to":
        who = seed_title or ("that title" if lang == "en" else "הכותר הזה")
        lead = f"Titles like {who}" if lang == "en" else f"כותרים דומים {_he_prefixed('ל', who)}"
        if services:
            lead = f"{lead} {services}"
    elif tool == "recommendations":
        base = "Picks for you" if lang == "en" else "המלצות בשבילך"
        noun = _noun(args, lang) if (args.get("genres") or args.get("type")) else ""
        if noun:
            base = f"{noun}, picked for you" if lang == "en" else f"{noun}, נבחרו בשבילך"
        lead = f"{base} {services}".strip()
    elif tool == "whats_new":
        base = "New arrivals" if lang == "en" else "חדש"
        lead = f"{base} {services}".strip()
    else:
        lead = f"{_noun(args, lang)} {services}".strip()
    return ", ".join([lead, *_extras(args, lang, person)])


# --- the "why" line -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WhyFacts:
    """What the server knows that can justify a list, gathered by the turn."""

    #: The title ``similar_to`` started from.
    seed_title: str | None = None
    #: The favourite a pick came from, and the member's rating of it.
    favourite: str | None = None
    favourite_rating: int | None = None
    #: A director or lead the member rated 8+, with its role.
    liked_person: str | None = None
    liked_role: Literal["director", "lead"] | None = None


_WHY: dict[Lang, dict[str, str]] = {
    "en": {
        "similar": "Because you asked for titles like {title}.",
        "favourite": "Because you rated {title} {rating}/10.",
        "favourite_unrated": "Picked from your favourite, {title}.",
        "director": "Includes a director you rated highly: {name}.",
        "lead": "Includes a lead you rated highly: {name}.",
        "best": "The best-scored {genre} {services} this month.",
    },
    "he": {
        "similar": "כי ביקשת כותרים כמו {title}.",
        "favourite": "כי דירגת את {title} {rating}/10.",
        "favourite_unrated": "נבחר לפי האהוב עליך, {title}.",
        "director": "יש כאן במאי שדירגת גבוה: {name}.",
        "lead": "יש כאן שחקן ראשי שדירגת גבוה: {name}.",
        "best": "{genre} עם הציון הגבוה ביותר {services} החודש.",
    },
}


def why(
    tool: str, args: Mapping[str, Any], lang: Lang, facts: WhyFacts | None = None
) -> str | None:
    """One line saying why this list, from data. First rule that applies wins.

    1. ``similar_to``: the title it started from.
    2. A pick's source favourite.
    3. A director or lead the member rated 8 or more.
    4. A sorted search for a genre on named services: the best-scored of them.
    """
    facts = facts or WhyFacts()
    table = _WHY[lang]
    if tool == "similar_to" and facts.seed_title:
        return table["similar"].format(title=facts.seed_title)
    if tool == "recommendations" and facts.favourite:
        if facts.favourite_rating is not None:
            return table["favourite"].format(title=facts.favourite, rating=facts.favourite_rating)
        return table["favourite_unrated"].format(title=facts.favourite)
    if facts.liked_person and facts.liked_role:
        return table["director" if facts.liked_role == "director" else "lead"].format(
            name=facts.liked_person
        )
    genres = _strings(args.get("genres"))
    services = _services_phrase(args, lang)
    if (
        tool == "search_titles"
        and genres
        and services
        and args.get("sort", "best")
        in (
            "best",
            "score",
        )
    ):
        key = _genre_key(genres[0])
        if len(genres) != 1:
            genre = _noun(args, lang)
        elif lang == "en":
            genre = {"science fiction": "sci-fi"}.get(key or "", key) if key else genres[0]
        else:
            genre = _GENRE_PLURALS[key][1] if key else genres[0]
        return table["best"].format(genre=genre, services=services)
    return None


# --- pills and chips ----------------------------------------------------------


def pills(tool: str, args: Mapping[str, Any], lang: Lang) -> list[dict[str, str]]:
    """One pill per argument that narrows the call, for the status line."""
    out: list[dict[str, str]] = []

    def add(kind: str, label: str) -> None:
        out.append({"kind": kind, "label": label})

    for name in _service_names(args):
        if name.strip().casefold() == "mine":
            add("services", "Your services" if lang == "en" else "השירותים שלך")
        else:
            add("services", name)
    kind = args.get("type")
    if kind in ("movie", "series"):
        add(
            "type",
            {
                "en": {"movie": "Movies", "series": "Series"},
                "he": {"movie": "סרטים", "series": "סדרות"},
            }[lang][kind],
        )
    for genre in _strings(args.get("genres")):
        key = _genre_key(genre)
        add("genre", genre if key is None or lang == "en" else _GENRE_ADJECTIVES_HE[key])
    minutes = _int(args.get("max_minutes"))
    if minutes:
        add("runtime", _hours(minutes, lang))
    year = _year_phrase(args, lang)
    if year:
        add("year", year)
    score = _int(args.get("min_score"))
    if score:
        add("score", f"Score {score}+" if lang == "en" else f"ציון {score}+")
    if args.get("person_id") is not None or args.get("person"):
        add("person", "A person" if lang == "en" else "אדם מסוים")
    for code in _strings(args.get("countries")):
        add("country", code.upper())
    language = args.get("language")
    if isinstance(language, str) and language:
        add("language", language)
    if args.get("skip") in ("listed", "watched"):
        add("skip", "Unseen" if lang == "en" else "שלא ראית")
    if args.get("availability") in ("any", "gone"):
        add("availability", "Any availability" if lang == "en" else "כל זמינות")
    query = args.get("query")
    if isinstance(query, str) and query.strip():
        add("query", f"“{query.strip()}”")
    if tool == "similar_to":
        add("similar", "Similar titles" if lang == "en" else "כותרים דומים")
    return out


def _without(args: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    return {k: v for k, v in args.items() if k not in keys}


#: The arguments each listing tool understands, so a chip never invents one.
SUPPORTED_ARGS: dict[str, frozenset[str]] = {
    "search_titles": frozenset(
        {
            "query",
            "services",
            "type",
            "genres",
            "year_from",
            "year_to",
            "min_score",
            "max_minutes",
            "skip",
            "sort",
            "availability",
            "person_id",
            "person_role",
            "countries",
            "language",
        }
    ),
    "recommendations": frozenset({"services", "type", "genres", "min_score", "max_minutes"}),
    "similar_to": frozenset({"services", "type", "min_score", "max_minutes"}),
    "whats_new": frozenset({"services"}),
}

MAX_CHIPS = 5


def refine_chips(tool: str, args: Mapping[str, Any], lang: Lang) -> list[dict[str, Any]]:
    """Edits to the call's arguments: ``{label, args}`` with the arguments to try.

    The client sends ``args`` back as the next call; nothing here runs a tool.
    """
    supported = SUPPORTED_ARGS.get(tool, frozenset())
    chips: list[dict[str, Any]] = []

    def add(label_en: str, label_he: str, new_args: dict[str, Any]) -> None:
        chips.append({"label": label_en if lang == "en" else label_he, "args": new_args})

    minutes = _int(args.get("max_minutes"))
    if "max_minutes" in supported:
        if minutes and minutes > 60:
            shorter = max(60, (minutes * 3 // 4) // 15 * 15)
            add("Shorter", "קצר יותר", {**args, "max_minutes": shorter})
        elif not minutes:
            add("Under 90 minutes", "עד 90 דקות", {**args, "max_minutes": 90})
    score = _int(args.get("min_score"))
    if "min_score" in supported:
        higher = min(90, (score or 60) + 10)
        if higher != score:
            add("Higher score", "ציון גבוה יותר", {**args, "min_score": higher})
    names = _service_names(args)
    if "services" in supported and names:
        add("Any service", "בכל שירות", _without(args, "services"))
    elif "services" in supported and tool != "whats_new":
        add("My services", "השירותים שלי", {**args, "services": ["mine"]})
    if "type" in supported:
        if not args.get("type"):
            add("Only movies", "רק סרטים", {**args, "type": "movie"})
        else:
            add("Any type", "בכל סוג", _without(args, "type"))
    if "skip" in supported and args.get("skip") != "listed":
        add("Only unseen", "רק מה שלא ראיתי", {**args, "skip": "listed"})
    if "genres" in supported and args.get("genres"):
        add("Any genre", "בכל ז'אנר", _without(args, "genres"))
    if "min_score" in supported and score:
        add("Any score", "בכל ציון", _without(args, "min_score"))
    if "max_minutes" in supported and minutes:
        add("Any length", "בכל אורך", _without(args, "max_minutes"))
    from eifo_api.chat.normalize import genre_in_query  # normalize imports this module

    near = genre_in_query(tool, args)
    if near is not None:
        # First: it fixes what the member most likely meant.
        chips.insert(
            0,
            {
                "label": f"{near} as a genre" if lang == "en" else f"{near} כז'אנר",
                "args": {**_without(args, "query"), "genres": [near]},
            },
        )
    return chips[:MAX_CHIPS]


# --- the catalog link -----------------------------------------------------------

_SORT_PARAM = {
    "score": "score",
    "israeli_score": "score_israeli",
    "year": "year",
    "name": "name",
    "newest": "recently_added",
}
_AVAILABLE_PARAM = {"any": "any", "gone": "gone"}


def catalog_href(
    tool: str,
    args: Mapping[str, Any],
    genre_ids: Callable[[Sequence[str]], Sequence[int]] | None = None,
) -> str | None:
    """The web catalog with the same filters, or None when it has no equivalent.

    Uses the query keys the web client reads (``web/js/format.js``). ``mine``
    leaves ``sources`` out: with none in the URL the page uses the member's own.
    """
    if tool != "search_titles":
        return None
    params: list[tuple[str, str]] = []
    query = args.get("query")
    if isinstance(query, str) and query.strip():
        params.append(("q", query.strip()))
    sources = [s.strip() for s in _service_names(args) if s.strip().casefold() != "mine"]
    if sources:
        params.append(("sources", ",".join(sources)))
    if args.get("type") in ("movie", "series"):
        params.append(("type", str(args["type"])))
    available = _AVAILABLE_PARAM.get(str(args.get("availability", "now")))
    if available:
        params.append(("available", available))
    sort = _SORT_PARAM.get(str(args.get("sort", "best")))
    if sort:
        params.append(("sort", sort))
    for key, name in (("year_from", "year_min"), ("year_to", "year_max")):
        value = _int(args.get(key))
        if value:
            params.append((name, str(value)))
    genres = _strings(args.get("genres"))
    if genres and genre_ids is not None:
        ids = genre_ids(genres)
        if ids:
            params.append(("genres", ",".join(str(i) for i in ids)))
    score = _int(args.get("min_score"))
    if score:
        params.append(("score_min", str(score)))
    minutes = _int(args.get("max_minutes"))
    if minutes:
        params.append(("runtime_max", str(minutes)))
    return CATALOG_PATH + ("?" + urlencode(params, safe=",") if params else "")
