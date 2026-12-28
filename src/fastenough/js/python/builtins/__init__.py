"""The built-in objects, one module per family (ADR 0041)."""

from __future__ import annotations

from typing import Any

from . import (
    array,
    array_buffer,
    async_function,
    async_generator,
    bigint,
    boolean,
    data_view,
    date,
    error,
    function,
    generator,
    global_eval,
    global_functions,
    iterator,
    json,
    map,
    math,
    number,
    object,
    promise,
    proxy,
    reflect,
    regexp,
    set,
    string,
    symbol,
    typed_array,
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
    generator,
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
    array_buffer,
    typed_array,
    data_view,
    promise,
    async_function,
    async_generator,
    reflect,
    proxy,
    global_eval,
)


def install(realm: Any) -> None:
    """Add the built-ins to a new realm."""
    for family in _FAMILIES:
        family.install(realm)
