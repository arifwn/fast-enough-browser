"""Throwing a JS value (ADR 0041; ``interpreter.driver`` has the contract)."""

from __future__ import annotations

from typing import Any

__all__ = ["JSThrow"]


class JSThrow(Exception):
    """A JS ``throw`` in flight, carrying the thrown engine value.

    JS ``catch`` and ``finally`` catch this class and nothing wider.
    """

    def __init__(self, value: Any) -> None:
        super().__init__(value)
        self.value = value
