"""The built-in objects, one module per family (ADR 0041)."""

from __future__ import annotations

from typing import Any

from . import array, error, function, global_functions, object

__all__ = ["install"]


def install(realm: Any) -> None:
    """Add the built-ins to a new realm."""
    for family in (object, function, array, error, global_functions):
        family.install(realm)
