"""Whether a box has a CSS mask (mask 1, ADR 0052)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["NO_MASK", "has_mask"]

#: The initial ``mask-image``.
NO_MASK = ("none",)


def has_mask(style: Mapping[str, Any]) -> bool:
    """Whether ``style`` has a ``mask-image`` other than ``none``."""
    images = style["mask-image"]
    return images != NO_MASK and any(item != "none" for item in images)
