"""Typed failures an adapter raises, so the turn loop can tell them apart."""

from __future__ import annotations


class ChatModelError(RuntimeError):
    """The model step failed in a way retrying will not fix (a bad request, say)."""


class ModelUnavailable(ChatModelError):  # noqa: N818
    """The runtime could not be reached or did not answer: refused, timed out, or 5xx.

    The turn loop turns this into the member-facing ``unavailable`` state.
    """


class ModelTimeout(ModelUnavailable):
    """The runtime was reached but did not answer within the provider timeout.

    A subclass, so a fallback profile is still tried; the turn loop gives it its own
    outcome and notice, because "unavailable" suggests an outage when the model is
    only slow.
    """

    def __init__(self, message: str, seconds: float | None = None) -> None:
        super().__init__(message)
        self.seconds = seconds


class ModelOutputError(ChatModelError):
    """The model answered, but its tool call stayed malformed after one correction."""
