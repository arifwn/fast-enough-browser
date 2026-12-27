"""``Function`` and ``Function.prototype`` (``sec-function-objects``)."""

from __future__ import annotations

from typing import Any

from fastenough.js.python.runtime.errors import throw_eval_error

from ._install import constructor


def function_constructor(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-function-p1-p2-pn-body``: needs evaluation (round 2)."""
    raise throw_eval_error("Function() is not supported yet")


def install(realm: Any) -> None:
    prototype = realm.intrinsics["%Function.prototype%"]
    constructor(realm, "Function", function_constructor, 1, prototype)
