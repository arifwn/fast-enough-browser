"""The limits of an agent (ADR 0040, "Limits and interrupts")."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Limits"]


@dataclass(frozen=True, slots=True)
class Limits:
    """What one agent may use.

    ``steps`` bounds one outermost run (what a step is belongs to the engine),
    ``memory`` is an estimate in bytes, ``call_depth`` the number of function
    calls on the stack, past which a script gets a ``RangeError``, and
    ``nested_runs`` how often Python may call back into JS while JS is
    calling Python. ``None`` means no limit.
    """

    steps: int | None = None
    memory: int | None = None
    call_depth: int = 10_000
    nested_runs: int = 32
