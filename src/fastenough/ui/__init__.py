"""The standalone browser application and its platform shells.

A shell is a module that adapts the browser to one desktop, toolkit or the
terminal. Shells are found through the ``fastenough.shells`` entry point group
(name -> module) and imported lazily, only when probed, so importing
``fastenough.ui`` never needs a GUI toolkit. See docs/adr/0009.

Every shell module provides two functions:

``probe() -> str | None``
    A cheap check: ``None`` if the shell can run here, otherwise the reason it
    cannot (wrong platform, no display, toolkit not installed, ...). Reasons
    for missing toolkits name the extra to install.
``run(url: str | None) -> int``
    Start the browser, optionally opening ``url``, and return an exit status.
    With ``--no-sandbox`` it is called with ``no_sandbox=True``.
    It raises ``ShellStartupError`` if it fails before entering its event
    loop, and the launcher then falls back to the next shell.
"""

from __future__ import annotations

import importlib
import logging
import sys
from functools import cache
from importlib.metadata import entry_points
from types import ModuleType

__all__ = [
    "ENTRY_POINT_GROUP",
    "ShellStartupError",
    "ShellUnavailableError",
    "default_shells",
    "installed_shells",
    "launch",
    "load_shell",
    "probe",
    "probe_shells",
]

ENTRY_POINT_GROUP = "fastenough.shells"

# sys.platform -> shells to try, best first. Unlisted platforms get the terminal.
_PLATFORM_SHELLS = {
    "linux": ("terminal",),
    "darwin": ("macos", "terminal"),
    "win32": ("windows", "terminal"),
    "cygwin": ("windows", "terminal"),
    "android": ("android",),
}

log = logging.getLogger(__name__)


class ShellUnavailableError(RuntimeError):
    """No shell, or not the requested shell, can run in this environment."""


class ShellStartupError(RuntimeError):
    """A shell failed to start, before entering its event loop."""


@cache
def installed_shells() -> dict[str, str]:
    """Installed shells, sorted by name: shell name -> module.

    If two distributions register the same name, the first one found wins.
    """
    found: dict[str, str] = {}
    for entry_point in entry_points(group=ENTRY_POINT_GROUP):
        found.setdefault(entry_point.name, entry_point.value)
    return dict(sorted(found.items()))


def default_shells(platform: str = sys.platform) -> tuple[str, ...]:
    """Names of the shells to try on ``platform``, best first."""
    return _PLATFORM_SHELLS.get(platform, ("terminal",))


def load_shell(name: str) -> ModuleType:
    """Import and return the shell module called ``name``."""
    try:
        module = installed_shells()[name]
    except KeyError:
        raise ValueError(f"unknown shell {name!r}") from None
    return importlib.import_module(module)


def probe(name: str) -> str | None:
    """Return ``None`` if shell ``name`` can run here, otherwise why it cannot."""
    if name not in installed_shells():
        return "not installed"
    try:
        shell = load_shell(name)
    except ImportError as exc:
        return f"cannot be imported: {exc}"
    return shell.probe()


def probe_shells(platform: str = sys.platform) -> list[tuple[str, str | None]]:
    """Probe every shell: the defaults for ``platform`` in the order they are
    tried, then the other installed shells by name."""
    names = list(default_shells(platform))
    names += [name for name in installed_shells() if name not in names]
    return [(name, probe(name)) for name in names]


def launch(
    url: str | None = None,
    name: str | None = None,
    platform: str = sys.platform,
    *,
    no_sandbox: bool = False,
    color_scheme: str | None = None,
    colors: str | None = None,
    fonts: str | None = None,
    images: str | None = None,
    render: str | None = None,
) -> int:
    """Run the browser and return its exit status.

    With ``name``, run only that shell. Otherwise try the default shells for
    ``platform`` in order, skipping those whose probe fails and falling back
    when one raises ``ShellStartupError``. Raise ``ShellUnavailableError`` when
    no shell could start. ``color_scheme`` (``"light"``, ``"dark"`` or
    ``"terminal"``), ``colors`` (``"page"`` or ``"terminal"``), ``fonts``
    (``"system"`` or ``"bitmap"``), ``images`` (how text mode draws images)
    and ``render`` (``"pixels"`` to start in pixel mode) are passed to the
    shell only when given.
    """
    options: dict[str, object] = {"no_sandbox": True} if no_sandbox else {}
    for key, value in (
        ("color_scheme", color_scheme),
        ("colors", colors),
        ("fonts", fonts),
        ("images", images),
        ("render", render),
    ):
        if value is not None:
            options[key] = value
    candidates = (name,) if name else default_shells(platform)
    reasons = []
    for index, candidate in enumerate(candidates):
        reason = probe(candidate)
        if reason is None:
            try:
                return load_shell(candidate).run(url, **options)
            except ShellStartupError as exc:
                reason = f"failed to start: {exc}"
                if index + 1 < len(candidates):
                    log.warning("the %s shell %s, falling back", candidate, reason)
        reasons.append(f"{candidate}: {reason}")
    if name:
        raise ShellUnavailableError(f"the {name} shell cannot run here ({reason})")
    raise ShellUnavailableError(f"no shell can run here ({'; '.join(reasons)})")
