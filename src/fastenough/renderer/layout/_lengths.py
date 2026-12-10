"""Shared length and percentage helpers for layout."""

from __future__ import annotations

from typing import Any

from fastenough.css import values


def has_percentage(val: Any) -> bool:
    """Return whether ``val`` is or contains a ``Percentage``."""
    if isinstance(val, values.Percentage):
        return True
    if isinstance(val, values.Calc):
        stack: list[Any] = [val.expression]
        while stack:
            node = stack.pop()
            if isinstance(node, values.Percentage):
                return True
            if isinstance(node, tuple):
                for item in node:
                    if isinstance(item, (values.Percentage, tuple)):
                        stack.append(item)
    return False


def resolve_non_pct_length(val: Any) -> float | None:
    """Resolve a computed length or non-percentage ``Calc``; return ``None`` otherwise."""
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, values.Calc) and not has_percentage(val):
        return float(val.resolve(0.0))
    return None
