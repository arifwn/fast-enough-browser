"""The standalone browser application and its platform shells.

A shell is a module that adapts the browser to one platform or toolkit. Shell
modules are imported lazily, only when selected, so importing ``fastenough.ui``
never needs a GUI toolkit (see docs/modules/ui.md).

Every shell module provides two functions:

``available() -> bool``
    Whether the shell can run here (right platform, display present, toolkit
    importable, and so on).
``run(url: str | None) -> int``
    Start the browser, optionally opening ``url``, and return an exit status.
"""

import importlib
import sys
from types import ModuleType

__all__ = [
    "SHELLS",
    "ShellUnavailableError",
    "default_shells",
    "load_shell",
    "select_shell",
]

# Shell name -> module implementing it.
SHELLS = {
    "linux": "fastenough.ui.shells.linux",
    "macos": "fastenough.ui.shells.macos",
    "windows": "fastenough.ui.shells.windows",
    "android": "fastenough.ui.shells.android",
    "terminal": "fastenough.ui.shells.terminal",
}

# sys.platform -> shells to try, best first. Unlisted platforms get the terminal.
_PLATFORM_SHELLS = {
    "linux": ("linux", "terminal"),
    "darwin": ("macos", "terminal"),
    "win32": ("windows", "terminal"),
    "cygwin": ("windows", "terminal"),
    "android": ("android",),
}


class ShellUnavailableError(RuntimeError):
    """No shell, or not the requested shell, can run in this environment."""


def default_shells(platform: str = sys.platform) -> tuple[str, ...]:
    """Names of the shells to try on ``platform``, best first."""
    return _PLATFORM_SHELLS.get(platform, ("terminal",))


def load_shell(name: str) -> ModuleType:
    """Import and return the shell module called ``name``."""
    try:
        module = SHELLS[name]
    except KeyError:
        raise ValueError(f"unknown shell {name!r}") from None
    return importlib.import_module(module)


def select_shell(name: str | None = None, platform: str = sys.platform) -> ModuleType:
    """Return the shell to run.

    With ``name``, return that shell if it is available. Otherwise return the
    first available shell for ``platform``. Raise ``ShellUnavailableError``
    when there is none.
    """
    candidates = (name,) if name else default_shells(platform)
    for candidate in candidates:
        shell = load_shell(candidate)
        if shell.available():
            return shell
    if name:
        raise ShellUnavailableError(f"the {name} shell cannot run here")
    tried = ", ".join(candidates)
    raise ShellUnavailableError(f"no shell can run here (tried: {tried})")
