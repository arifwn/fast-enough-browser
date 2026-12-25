"""A window on a Wayland desktop, in pure Python (ADR 0043).

It imports no engine module; pages and the browser's controls are drawn in
engine processes.
"""

from __future__ import annotations

import logging
import os
import signal
import sys


def probe() -> str | None:
    if sys.platform != "linux":
        return "needs Linux"
    if os.environ.get("WAYLAND_SOCKET"):
        return None  # connecting would use the socket up
    if not os.environ.get("WAYLAND_DISPLAY"):
        return "needs a Wayland desktop (WAYLAND_DISPLAY is not set)"
    from ..wayland import Display

    try:
        display = Display.connect()
    except Exception as error:  # noqa: BLE001 - whatever it is, say it
        return f"cannot use the Wayland display: {error}"
    display.close()
    return None


def _factories(no_sandbox: bool, color_scheme: str):
    """Where pages and the controls run, as the terminal shell chooses it: in
    locked engine processes where the sandbox is sufficient."""

    def sandboxed(progress):
        from ..dump import _sandbox_pages

        return _sandbox_pages(progress=progress, color_scheme=color_scheme, fonts=True)

    def in_process(progress):
        from fastenough.driver import InProcessPages
        from fastenough.renderer import SystemFontSource

        return InProcessPages(
            progress=progress, color_scheme=color_scheme, fonts=SystemFontSource()
        )

    def pages(progress):
        if no_sandbox:
            return in_process(progress), None
        factory, why = sandboxed(progress)
        if factory is None:
            return in_process(progress), why
        return factory, None

    def controls(progress):
        # The controls are the browser's own document, so running them in this
        # process is safe where there is no sandbox.
        factory, _ = sandboxed(progress)
        return in_process(progress) if factory is None else factory

    return pages, controls


def run(
    url: str | None,
    *,
    no_sandbox: bool = False,
    color_scheme: str = "light",
    colors: str = "page",
) -> int:
    """Browse in a window until the user closes it.

    ``color_scheme`` is ``"light"`` or ``"dark"`` (``"terminal"`` means light
    here) for pages and for the controls. ``colors`` is the terminal's.
    """
    from .. import ShellStartupError
    from ..dump import _refuse
    from ..loop import EventLoop
    from ..wayland import Display
    from ..wayland.browser import WaylandBrowser

    scheme = "dark" if color_scheme == "dark" else "light"
    try:
        display = Display.connect()
    except Exception as error:
        raise ShellStartupError(str(error)) from error
    # A page whose images or fonts fail is ordinary: say nothing of it.
    renderer_log = logging.getLogger("fastenough.renderer")
    level = renderer_log.level
    renderer_log.setLevel(logging.ERROR)
    pages, controls = _factories(no_sandbox, scheme)
    try:
        with EventLoop() as loop:
            browser = WaylandBrowser(
                display,
                loop,
                pages,
                controls,
                _refuse,
                color_scheme=scheme,
                unsandboxed=no_sandbox,
            )
            for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                loop.add_signal(number, browser.quit)
            try:
                browser.start(url)
                loop.run()
            finally:
                browser.close()
    finally:
        renderer_log.setLevel(level)
        display.close()
    return 0
