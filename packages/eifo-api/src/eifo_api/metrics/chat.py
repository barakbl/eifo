"""Chat's figures: how turns end, how fast, how busy the queue is, and whether the model is up.

Turns, busy rejections and the timing histograms are counted as they happen, in
the traffic registry (so they follow its multiprocess rules). Queue depth and
the runtime's health are read when Prometheus scrapes, in
:mod:`eifo_api.routers.monitoring`.

Labels are only an outcome (a fixed word) or a profile key (from config), never
a member id, an email or any text.
"""

from __future__ import annotations

from prometheus_client import Counter, Histogram

from eifo_api.metrics import PREFIX
from eifo_api.metrics.traffic import REGISTRY
from eifo_core.settings import Settings

#: Every outcome a turn can end with (see ``eifo_api.chat.turn``), so each has a
#: series from the first scrape and a graph of "failed" is not an empty one.
OUTCOMES = (
    "answered",
    "listed",
    "clarified",
    "declined",
    "empty",
    "not_found",
    "truncated",
    "exhausted",
    "stopped",
    "cancelled",
    "busy",
    "unavailable",
    "timeout",
    "model_error",
    "failed",
)

#: Why a turn counted as declined: the exact sentence, the sentence with other words or
#: punctuation, or no tool call with text that may not be shown. Other outcomes use "".
DECLINE_REASONS = ("exact", "near", "no_tool")

TURNS = Counter(
    f"{PREFIX}chat_turns",
    "Chat turns, by how they ended.",
    ("outcome", "reason"),
    registry=REGISTRY,
)
BUSY_REJECTIONS = Counter(
    f"{PREFIX}chat_busy_rejections",
    "Messages turned away because the line for the model was full.",
    registry=REGISTRY,
)
FIRST_CARDS = Histogram(
    f"{PREFIX}chat_first_cards_seconds",
    "Seconds from the model starting a turn to the first result cards.",
    ("profile",),
    buckets=(0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120),
    registry=REGISTRY,
)
DONE = Histogram(
    f"{PREFIX}chat_done_seconds",
    "Seconds from the model starting a turn to the end of the answer.",
    ("profile",),
    buckets=(0.5, 1, 2, 5, 10, 15, 30, 60, 120, 240),
    registry=REGISTRY,
)
TOKENS_PER_SECOND = Histogram(
    f"{PREFIX}chat_tokens_per_second",
    "How fast the model wrote, in output tokens per second of the turn.",
    ("profile",),
    buckets=(1, 2, 5, 10, 20, 40, 80, 160),
    registry=REGISTRY,
)


def prime(settings: Settings) -> None:
    """Give every fixed outcome and configured profile a series at zero."""
    for outcome in OUTCOMES:
        if outcome == "declined":
            for reason in DECLINE_REASONS:
                TURNS.labels(outcome, reason)
        else:
            TURNS.labels(outcome, "")
    for key in settings.chat.profiles:
        FIRST_CARDS.labels(key)
        DONE.labels(key)
        TOKENS_PER_SECOND.labels(key)


def observe_turn(
    *,
    outcome: str,
    decline_reason: str | None = None,
    profile: str,
    first_cards_seconds: float | None,
    done_seconds: float | None,
    output_tokens: int,
) -> None:
    """Count one stored turn. ``done_seconds`` is None for a turn the model never ran."""
    label = outcome if outcome in OUTCOMES else "failed"
    reason = decline_reason if decline_reason in DECLINE_REASONS else ""
    TURNS.labels(label, reason if label == "declined" and reason else "").inc()
    if first_cards_seconds is not None:
        FIRST_CARDS.labels(profile).observe(first_cards_seconds)
    if done_seconds is not None:
        DONE.labels(profile).observe(done_seconds)
        if output_tokens > 0 and done_seconds > 0:
            TOKENS_PER_SECOND.labels(profile).observe(output_tokens / done_seconds)


def busy_rejected() -> None:
    BUSY_REJECTIONS.inc()


def busy_rejections() -> int:
    """Rejections counted by this process since it started."""
    return int(BUSY_REJECTIONS._value.get())  # prometheus_client has no public reader
