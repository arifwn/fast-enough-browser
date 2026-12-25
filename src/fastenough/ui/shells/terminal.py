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


def _pages(no_sandbox: bool):
    """The navigator's page factory, given the page's progress callback.

    The one place that chooses where pages run. ``pages(progress)`` returns
    the factory and, when web pages must be refused, the reason: pages run in
    a locked engine process when the sandbox is sufficient here, in this
    process otherwise, where only local pages open unless ``--no-sandbox``.
    """

    def pages(progress):
        from fastenough.driver import InProcessPages

        if no_sandbox:
            return InProcessPages(progress=progress), None
        from ..dump import _sandbox_pages

        sandbox, why = _sandbox_pages(progress=progress)
        if sandbox is None:
            return InProcessPages(progress=progress), why
        return sandbox, None

    return pages


def run(url: str | None, *, no_sandbox: bool = False) -> int:
    """Browse in this terminal until the user quits."""
    from .. import ShellStartupError
    from ..loop import EventLoop
    from ..term import capabilities
    from ..term.browser import TerminalBrowser
    from ..term.output import Screen

    try:
        found = capabilities.detect(0, 1)
    except OSError as error:
        raise ShellStartupError(str(error)) from error
    abilities = found.capabilities
    logger = logging.getLogger("fastenough")
    with EventLoop() as loop:
        screen = Screen(
            1,
            0,
            depth=abilities.depth,
            mouse_motion=True,
            synchronized=abilities.synchronized,
            kitty_keyboard=abilities.kitty_keyboard,
            graphics=abilities.images
            if abilities.images in ("kitty", "iterm2", "sixel")
            else None,
            cell_size=abilities.cell_size,
        )
        browser = TerminalBrowser(
            screen, loop, abilities, _pages(no_sandbox), no_sandbox=no_sandbox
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
