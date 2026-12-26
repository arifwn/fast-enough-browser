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


def _factories(no_sandbox: bool, color_scheme: str, fonts: str = "system"):
    """Where pages and the controls run, as the terminal shell chooses it: in
    locked engine processes where the sandbox is sufficient. ``fonts`` of
    ``"bitmap"`` draws with the built-in bitmap font instead of the installed
    fonts."""
    from .._factory import PageFactory

    system = fonts == "system"

    def sandboxed(progress, system=system, scheme=color_scheme):
        from ..dump import _sandbox_pages

        return _sandbox_pages(progress=progress, color_scheme=scheme, fonts=system)

    def in_process(progress, system=system, scheme=color_scheme):
        from fastenough.driver import InProcessPages

        options = {"progress": progress, "color_scheme": scheme}
        if system:
            from fastenough.renderer import SystemFontSource

            options["fonts"] = SystemFontSource()
        return InProcessPages(**options)

    def pages(progress):
        def factory(make, first, *, shared=False):
            return PageFactory(make, fonts, color_scheme, first, shared=shared)

        def here(system, scheme):
            return in_process(progress, system, scheme)

        if no_sandbox:
            return factory(here, in_process(progress)), None
        sandbox, why = sandboxed(progress)
        if sandbox is None:
            return factory(here, in_process(progress)), why

        def there(system, scheme):
            from fastenough.sandbox import SandboxPages

            return SandboxPages(progress=progress, color_scheme=scheme, fonts=system)

        return factory(there, sandbox, shared=True), None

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
    fonts: str = "system",
    images: str = "auto",
    render: str = "auto",
) -> int:
    """Browse in a window until the user closes it.

    ``color_scheme`` is ``"light"`` or ``"dark"`` (``"terminal"`` means light
    here) for pages and for the controls. ``fonts`` is ``"system"`` or
    ``"bitmap"``. ``colors``, ``images`` and ``render`` are the terminal's: a
    window always draws pixels, so they change nothing here.
    """
    from fastenough.driver.downloads import download_state_file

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
    pages, controls = _factories(no_sandbox, scheme, fonts)
    try:
        with EventLoop() as loop:
            browser = WaylandBrowser(
                display,
                loop,
                pages,
                controls,
                _refuse,
                color_scheme=scheme,
                fonts=fonts,
                unsandboxed=no_sandbox,
                state=download_state_file(),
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
