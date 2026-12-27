"""The built-in objects, one module per family (ADR 0041)."""

from __future__ import annotations

from typing import Any

from . import (
    array,
    bigint,
    boolean,
    date,
    error,
    function,
    global_eval,
    global_functions,
    iterator,
    json,
    map,
    math,
    number,
    object,
    proxy,
    reflect,
    regexp,
    set,
    string,
    symbol,
    uri,
    weak,
)

__all__ = ["install"]

# In order: a family may use the intrinsics of those before it.
_FAMILIES = (
    object,
    function,
    array,
    iterator,
    error,
    symbol,
    global_functions,
    boolean,
    number,
    bigint,
    string,
    math,
    json,
    uri,
    date,
    regexp,
    map,
    set,
    weak,
    reflect,
    proxy,
    global_eval,
)


def install(realm: Any) -> None:
    """Add the built-ins to a new realm."""
    for family in _FAMILIES:
        family.install(realm)
