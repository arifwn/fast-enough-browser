"""Linux desktop shell (X11 or Wayland). Toolkit not chosen yet."""

import os
import sys

from . import not_implemented


def available() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    return bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))


def run(url: str | None) -> int:
    return not_implemented("linux")
