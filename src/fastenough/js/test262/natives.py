"""Harness helpers that the runner does itself, so that a test measures the
engine and not the helper.

``buildString`` of ``harness/regExpUtils.js`` joins the code points of a
regexp property escape test in a JS loop over up to 1.1 million of them,
which uses up the step budget before any matching starts. The runner lets
the harness run as shipped and then replaces that one global with a host
function, but only if the function's source is the one known here.
"""

from __future__ import annotations

import hashlib
import re
import sys
from typing import Any

__all__ = [
    "REGEXP_UTILS",
    "install_build_string",
    "is_known_build_string",
    "warn_unknown",
]

#: The harness file whose ``buildString`` is replaced, as its script URL.
REGEXP_UTILS = "harness/regExpUtils.js"

#: SHA-256 of the source of ``buildString`` that the host function copies.
_BUILD_STRING_SHA256 = (
    "aa296fe2ed274a60205cdec2c020a71b8233f878dc6c3515ed0a12ab2fdd37a1"
)

_BUILD_STRING = re.compile(r"^function buildString\(.*?^\}$", re.MULTILINE | re.DOTALL)

#: The most code points (and array items) one call takes: all of Unicode
#: plus room to spare, so that a call is bounded in time and memory.
_MAX_ITEMS = 1 << 22

#: How many characters are made at once: a list of a million small strings
#: would be many times the size of the result.
_CHUNK = 1 << 16

_warned = False


def is_known_build_string(source: str) -> bool:
    """Whether ``source``, the text of ``regExpUtils.js``, has the
    ``buildString`` that :func:`install_build_string` copies.
    """
    found = _BUILD_STRING.findall(source.replace("\r\n", "\n"))
    if len(found) != 1:
        return False
    return hashlib.sha256(found[0].encode()).hexdigest() == _BUILD_STRING_SHA256


def warn_unknown() -> None:
    """Say on stderr, once in this process, that nothing is replaced."""
    global _warned
    if not _warned:
        _warned = True
        print(
            f"js_test262: {REGEXP_UTILS} has a buildString this runner does "
            "not know, so it runs as shipped",
            file=sys.stderr,
        )


def install_build_string(realm: Any) -> None:
    """Replace the global ``buildString`` of ``realm``; call it after the
    harness file that declares it has run.
    """
    function = realm.host_function(_build_string, "buildString", 1)
    realm.global_object.set("buildString", function)


def _items(array: Any) -> list[Any]:
    length = array.get("length")
    if not 0 <= length <= _MAX_ITEMS:
        raise _range_error("buildString: too many items")
    return [array.get(index) for index in range(int(length))]


def _range_error(message: str) -> Exception:
    from fastenough.js.api import errors

    return errors.RangeError(message)


def _code_point(value: Any) -> int:
    if not (isinstance(value, float) and value.is_integer() and 0 <= value <= 0x10FFFF):
        raise _range_error(f"Invalid code point {value}")
    return int(value)


def _build_string(args: Any) -> str:
    """``buildString`` in Python: ``loneCodePoints``, then each range.

    The result is an ordinary ``str`` of one character per code point.
    Surrogates stay surrogate code points, so a high one followed by a low
    one is a pair to the engine, as when JS concatenates them.
    """
    from fastenough.js.api.values import Null, Undefined

    lone = args.get("loneCodePoints")
    # ``fromCodePoint.apply(null, undefined)`` takes no arguments.
    points = [] if lone is Undefined or lone is Null else _items(lone)
    parts = ["".join([chr(_code_point(point)) for point in points])]
    total = len(points)
    for pair in _items(args.get("ranges")):
        start, end = pair.get(0), pair.get(1)
        if not start <= end:
            continue
        first, last = _code_point(start), _code_point(end)
        total += last - first + 1
        if total > _MAX_ITEMS:
            raise _range_error("buildString: the string is too long")
        for low in range(first, last + 1, _CHUNK):
            high = min(low + _CHUNK, last + 1)
            parts.append("".join(map(chr, range(low, high))))
    return "".join(parts)
