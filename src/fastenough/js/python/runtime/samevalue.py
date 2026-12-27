"""``SameValue`` in a module that imports nothing of the runtime, for the
property descriptors. ``comparison`` re-exports it.
"""

from __future__ import annotations

import math
from typing import Any

from fastenough.js.api.values import BigInt


def same_value(x: Any, y: Any) -> bool:
    """``SameValue`` (``sec-samevalue``)."""
    if type(x) is float:
        if type(y) is not float:
            return False
        if math.isnan(x):
            return math.isnan(y)
        if x == 0 and y == 0:
            return str(x) == str(y)
        return x == y
    return same_value_non_number(x, y)


def same_value_non_number(x: Any, y: Any) -> bool:
    """``SameValueNonNumber`` (``sec-samevaluenonnumber``)."""
    if type(x) is str or type(x) is bool or type(x) is BigInt:
        return type(x) is type(y) and x == y
    return x is y
