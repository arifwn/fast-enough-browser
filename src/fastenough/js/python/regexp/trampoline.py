"""Recursive algorithms without the Python stack.

A function that would call itself is written as a generator that yields the
generator of the sub-call and receives its result back. Nesting then costs a
list entry, not a stack frame, whatever the depth of the pattern or of the
caller's own stack.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

__all__ = ["run"]


def run(generator: Generator[Any, Any, Any]) -> Any:
    """Run ``generator`` and every generator it yields, returning its result."""
    stack = [generator]
    value = None
    while True:
        try:
            child = stack[-1].send(value)
        except StopIteration as stop:
            stack.pop()
            value = stop.value
            if not stack:
                return value
        else:
            stack.append(child)
            value = None
