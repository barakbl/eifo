"""Typed failures an adapter raises, so the turn loop can tell them apart."""

from __future__ import annotations


class ChatModelError(RuntimeError):
    """The model step failed in a way retrying will not fix (a bad request, say)."""


class ModelUnavailable(ChatModelError):  # noqa: N818
    """The runtime could not be reached or did not answer: refused, timed out, or 5xx.

    The turn loop turns this into the member-facing ``unavailable`` state.
    """


class ModelOutputError(ChatModelError):
    """The model answered, but its tool call stayed malformed after one correction."""
