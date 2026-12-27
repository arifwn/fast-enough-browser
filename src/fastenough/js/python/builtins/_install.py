"""Helpers for setting up the built-ins of a realm."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastenough.js.python.runtime.descriptors import PropertyDescriptor
from fastenough.js.python.runtime.functions import create_builtin_function
from fastenough.js.python.runtime.symbols import Symbol


def method(
    realm: Any,
    target: Any,
    key: Any,
    behaviour: Callable[..., Any],
    length: int,
) -> Any:
    """A built-in method: writable and configurable, not enumerable."""
    function = create_builtin_function(behaviour, length, key, realm=realm)
    target.define_hidden(key, function)
    return function


def getter(
    realm: Any, target: Any, key: str | Symbol, behaviour: Callable[..., Any]
) -> None:
    """A built-in accessor with only a getter."""
    function = create_builtin_function(behaviour, 0, key, realm=realm, prefix="get")
    target.properties[key] = PropertyDescriptor(
        get=function,
        set=None,
        enumerable=False,
        configurable=True,
    ).complete()


def constructor(
    realm: Any,
    name: str,
    behaviour: Callable[..., Any],
    length: int,
    prototype: Any,
    *,
    parent: Any = None,
) -> Any:
    """A built-in constructor, its ``prototype`` and the global property."""
    function = create_builtin_function(
        behaviour, length, name, realm=realm, prototype=parent, constructor=True
    )
    function.properties["prototype"] = PropertyDescriptor(
        prototype, False, False, False
    )
    prototype.define_hidden("constructor", function)
    realm.intrinsics[f"%{name}%"] = function
    realm.global_object.define_hidden(name, function)
    return function
