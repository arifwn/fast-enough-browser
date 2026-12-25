"""Text-mode shell for consoles, drawn with VT escape sequences. Stdlib only.

It does not use ``curses``, which CPython on Windows lacks. See docs/adr/0010.
"""

from __future__ import annotations

import logging
import os
import sys


def probe() -> str | None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return "standard input and output must be a terminal"
    return None


class _PageFactory:
    """The page factory, with the font choice as an attribute.

    Engines get their fonts when they start, so there is one factory per
    choice, made when a page first needs it. ``color_scheme`` is passed on to
    the factory that makes a page.
    """

    def __init__(self, make, fonts: str, color_scheme: str, first) -> None:
        self._make = make  # make(system, color_scheme) -> factory
        self._made = {fonts == "system": first}
        self.fonts = fonts
        self.color_scheme = color_scheme

    def __call__(self, *args):
        system = self.fonts == "system"
        factory = self._made.get(system)
        if factory is None:
            factory = self._made[system] = self._make(system, self.color_scheme)
        factory.color_scheme = self.color_scheme
        return factory(*args)

    def close(self) -> None:
        for factory in self._made.values():
            close = getattr(factory, "close", None)
            if close is not None:
                close()


def _pages(no_sandbox: bool, color_scheme: str, fonts: str = "system"):
    """The navigator's page factory, given the page's progress callback.

    The one place that chooses where pages run. ``pages(progress)`` returns
    the factory and, when web pages must be refused, the reason: pages run in
    a locked engine process when the sandbox is sufficient here, in this
    process otherwise, where only local pages open unless ``--no-sandbox``.
    With ``fonts="system"`` pixel frames use the installed fonts; text mode
    measures in cells either way. The factory's ``fonts`` and
    ``color_scheme`` may be changed for the pages made afterwards.
    """
    system = fonts == "system"

    def pages(progress):
        from fastenough.driver import InProcessPages

        def here(system, color_scheme):
            options = {"progress": progress, "color_scheme": color_scheme}
            if system:
                from fastenough.renderer import SystemFontSource

                options["fonts"] = SystemFontSource()
            return InProcessPages(**options)

        def factory(make, first, why):
            return _PageFactory(make, fonts, color_scheme, first), why

        if no_sandbox:
            return factory(here, here(system, color_scheme), None)
        from ..dump import _sandbox_pages

        # Indexing the fonts reports progress while the browser that asked
        # is still being made: pass reports on only once the factory exists.
        ready = False

        def relay(event):
            if ready:
                progress(event)

        sandbox, why = _sandbox_pages(
            progress=relay, color_scheme=color_scheme, fonts=system
        )
        ready = True
        if sandbox is None:
            return factory(here, here(system, color_scheme), why)

        def sandboxed(system, color_scheme):
            from fastenough.sandbox import SandboxPages

            return SandboxPages(progress=relay, color_scheme=color_scheme, fonts=system)

        return factory(sandboxed, sandbox, None)

    return pages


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
    """Browse in this terminal until the user quits.

    ``color_scheme`` is ``"light"``, ``"dark"`` or ``"terminal"`` (dark when
    the terminal's background is), ``colors`` ``"page"`` or ``"terminal"``,
    ``fonts`` ``"system"`` or ``"bitmap"`` (for pixel mode). ``images`` and
    ``render`` override what the terminal is found to do
    (:func:`~fastenough.ui.term.capabilities.detect`): ``render="pixels"``
    starts in pixel mode where the terminal shows images.
    """
    from .. import ShellStartupError
    from ..loop import EventLoop
    from ..term import capabilities
    from ..term.browser import TerminalBrowser
    from ..term.output import Screen

    try:
        found = capabilities.detect(0, 1, images=images, render=render)
    except OSError as error:
        raise ShellStartupError(str(error)) from error
    abilities = found.capabilities
    scheme = color_scheme
    if color_scheme == "terminal":
        scheme = "dark" if abilities.dark else "light"
    logger = logging.getLogger("fastenough")
    with EventLoop() as loop:
        screen = Screen(
            1,
            0,
            depth=abilities.depth,
            mouse_motion=True,
            synchronized=abilities.synchronized,
            kitty_keyboard=abilities.kitty_keyboard,
            graphics=abilities.protocol,
            cell_size=abilities.cell_size,
        )
        browser = TerminalBrowser(
            screen,
            loop,
            abilities,
            _pages(no_sandbox, scheme, fonts),
            no_sandbox=no_sandbox,
            color_scheme=color_scheme,
            colors=colors,
            fonts=fonts,
        )
        screen.on_stall = browser.quit
        handler = browser.log_handler()
        propagate, logger.propagate = logger.propagate, False
        logger.addHandler(handler)
        try:
            try:
                screen.enter()
            except Exception as error:  # termios.error is not an OSError
                raise ShellStartupError(
                    f"cannot set the terminal up: {error}"
                ) from error
            with screen:
                screen.attach(
                    loop,
                    on_resize=browser.resize,
                    on_repaint=browser.repaint,
                    on_quit=browser.quit,
                )
                if os.name == "posix":
                    from ..term.input_posix import PosixInput

                    source = PosixInput(
                        0,
                        loop,
                        browser.handle,
                        decoder=found.decoder,
                        on_eof=browser.quit,
                    )
                else:
                    from ..term.input_windows import WindowsInput

                    source = WindowsInput(loop, browser.handle, on_eof=browser.quit)
                source.start()
                if hasattr(source, "poll"):
                    browser.source = source
                try:
                    for event in found.events:
                        loop.call_soon(browser.handle, event)
                    loop.call_soon(browser.start, url)
                    loop.run()
                finally:
                    source.stop()
        finally:
            browser.close()
            logger.removeHandler(handler)
            logger.propagate = propagate
    return 0
