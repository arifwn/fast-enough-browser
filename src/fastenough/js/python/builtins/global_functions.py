"""The function properties of the global object
(``sec-function-properties-of-the-global-object``).
"""

from __future__ import annotations

import math
from typing import Any

from fastenough.js.python.runtime import conversions, numbers
from fastenough.js.python.runtime.functions import arg

from ._install import method


def is_nan(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-isnan-number``."""
    return math.isnan((yield conversions.to_number(arg(args, 0))))


def is_finite(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-isfinite-number``."""
    return math.isfinite((yield conversions.to_number(arg(args, 0))))


def parse_int(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-parseint-string-radix``."""
    text = yield conversions.to_string(arg(args, 0))
    radix = yield conversions.to_int32(arg(args, 1))
    return numbers.parse_int(text, radix)


def parse_float(this: Any, args: list[Any], new_target: Any) -> Any:
    """``sec-parsefloat-string``."""
    return numbers.parse_float((yield conversions.to_string(arg(args, 0))))


def install(realm: Any) -> None:
    global_object = realm.global_object
    method(realm, global_object, "isFinite", is_finite, 1)
    method(realm, global_object, "isNaN", is_nan, 1)
    method(realm, global_object, "parseFloat", parse_float, 1)
    method(realm, global_object, "parseInt", parse_int, 2)
