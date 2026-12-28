"""``Promise`` (``sec-promise-objects``).

The abstract operations other code calls are in
:mod:`fastenough.js.python.runtime.promises`. Filled by the js-promises step
of JS round 3.
"""

from __future__ import annotations

from typing import Any


def install(realm: Any) -> None:
    """Add ``Promise`` to ``realm`` (nothing yet)."""
