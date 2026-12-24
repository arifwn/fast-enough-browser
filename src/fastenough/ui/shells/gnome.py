"""GNOME desktop shell: GTK 4 through PyGObject (``pip install fastenough[gnome]``)."""

from __future__ import annotations

import os


def probe() -> str | None:
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return "no display (DISPLAY and WAYLAND_DISPLAY are unset)"
    try:
        import gi
    except ImportError:
        return "PyGObject is not installed (pip install fastenough[gnome])"
    try:
        gi.require_version("Gtk", "4.0")
    except ValueError:
        return "GTK 4 is not installed (install it with the system package manager)"
    return None


def run(url: str | None, *, no_sandbox: bool = False) -> int:
    from .. import ShellStartupError

    # So that the launcher goes on to the terminal shell.
    raise ShellStartupError("the GNOME shell is not implemented yet")
