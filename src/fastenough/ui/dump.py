"""``fastenough --dump`` and ``fastenough --screenshot``: load one page, write it, exit.

The page is loaded through :class:`~fastenough.driver.Navigator` and runs in a
locked engine process (:class:`~fastenough.sandbox.SandboxPages`, ADR 0021).
Where the lock is not sufficient, everything but ``about:`` is refused unless the
caller asks for ``--no-sandbox``, which runs the page in this process and says
so (ADR 0043). Everything written to the terminal that came from a page or a
server has its control characters replaced.
"""

from __future__ import annotations

import base64
import ipaddress
import logging
import os
import re
import selectors
import shutil
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlsplit

from fastenough.driver import Navigator
from fastenough.net import Session
from fastenough.renderer.grid import TextGrid
from fastenough.renderer.images.png import write_png
from fastenough.sandbox import EngineError, SandboxPages
from fastenough.ui.term.capabilities import Capabilities, detect
from fastenough.ui.term.colors import TerminalColors

__all__ = ["run"]

_MAX_PAGE_HEIGHT = 16_384
# A page may refresh itself; only quick ones are followed, and not for ever.
_MAX_REFRESH_DELAY = 5.0
_MAX_REFRESHES = 5
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]+:")
# What is typed with one of these is a URL.
_OPENED = ("https:", "http:", "file:", "about:", "data:")
_PATH_STARTS = ("/", "./", "../", "~", ".\\")
_PORT = re.compile(r"[0-9]+(?:[/?#]|$)")
# A host, an optional port and whatever follows.
# File name endings that are no top-level domain (``.md``, ``.py``, ``.sh`` and
# ``.zip`` are, so they are not here): a missing ``page.htm`` is a missing
# file, not the host ``page.htm``.
_FILE_ENDINGS = frozenset(
    [
        "html",
        "htm",
        "xhtml",
        "xht",
        "shtml",
        "txt",
        "text",
        "svg",
        "svgz",
        "png",
        "apng",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "bmp",
        "ico",
        "avif",
        "css",
        "js",
        "mjs",
        "json",
        "xml",
        "pdf",
        "csv",
        "gz",
    ]
)
_ADDRESS = re.compile(
    r"(?P<host>\[[^\]]*\]|[^\[\]/?#:@\\]+)(?::(?P<port>[0-9]{1,5}))?(?:[/?#].*)?"
)


def _clean(text: str) -> str:
    """``text`` without the characters that would steer the terminal."""
    return "".join(
        "?" if unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" else c
        for c in text
    )


def _short(url: str) -> str:
    return _clean(url if len(url) <= 70 else f"{url[:44]}...{url[-23:]}")


def _sandbox_pages(**options: Any) -> tuple[SandboxPages | None, str]:
    """The sandboxed page factory, or ``None`` and why there is none here."""
    if sys.platform != "linux":
        return None, f"process sandboxing is not implemented for {sys.platform}"
    pages = SandboxPages(**options)
    try:
        report = pages.report()
    except EngineError as error:
        pages.close()
        return None, str(error)
    if not report.sufficient:
        pages.close()
        reasons = "; ".join(f"{k}: {v}" for k, v in report.not_applied.items())
        return None, reasons
    return pages, ""


def _refuse(why: str) -> Callable[[str], str | None]:
    """The navigator's check when pages would run in this process."""

    def check(url: str) -> str | None:
        if urlsplit(url).scheme.lower() == "about":
            return None
        return (
            f"there is no sufficient sandbox here ({why}), so this is refused; "
            "--no-sandbox opens it unprotected"
        )

    return check


def _target(source: str) -> str:
    """The URL for what was typed: ``-``, a file path or a URL.

    As browsers decide it, but without a search engine. In this order: an
    existing file or directory; a URL with a scheme this browser opens; a
    host, with an optional port and path, which gets ``https://`` (``http://``
    for ``localhost`` and IP addresses); a URL with another scheme, as
    written. Anything else raises ``ValueError``.
    """
    if source == "-":
        data = base64.b64encode(sys.stdin.buffer.read()).decode("ascii")
        return f"data:text/html;base64,{data}"
    try:
        path = Path(source)
        if source.startswith("~"):
            path = path.expanduser()
        exists = path.exists()
    except (OSError, ValueError, RuntimeError):
        exists = False
    if exists:
        return path.resolve().as_uri()
    if source.lower().startswith(_OPENED):
        return source
    if not source.startswith(_PATH_STARTS):
        url = _web_address(source)
        if url is not None:
            return url
        other = _SCHEME.match(source)
        # "example.com:99999" and "devbox:8000" are bad addresses, not URLs.
        if other and "." not in other[0] and not _PORT.match(source, other.end()):
            return source
    raise ValueError(f"no such file: {source} (type a URL or a file path)")


def _web_address(source: str) -> str | None:
    """``source`` as an ``http`` or ``https`` URL if it begins with a host."""
    if any(c.isspace() or unicodedata.category(c) == "Cc" for c in source):
        return None
    match = _ADDRESS.fullmatch(source)
    if match is None or int(match["port"] or 0) > 65535:
        return None
    host = match["host"]
    if host.startswith("["):
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            return None
        return f"http://{source}"
    labels = host.removesuffix(".").split(".")
    name = ".".join(labels).lower()
    if name == "localhost" or name.endswith(".localhost"):
        return f"http://{source}"
    if labels[-1].isdigit():  # an IPv4 address or nothing
        try:
            ipaddress.IPv4Address(name)
        except ValueError:
            return None
        return f"http://{source}"
    if len(labels) < 2 or not all(map(_is_label, labels)):
        return None
    if labels[-1].lower() in _FILE_ENDINGS and source == host:
        return None
    return f"https://{source}"


def _is_label(label: str) -> bool:
    """Whether ``label`` may be a part of a host name, internationalized ones
    included (letters, marks and digits of any script)."""
    return (
        bool(label)
        and not label.startswith("-")
        and not label.endswith("-")
        and all(c in "-_" or unicodedata.category(c)[0] in "LMN" for c in label)
    )


class _Terminal(logging.Handler):
    """Messages on ``stream``: one status line, and lines above it."""

    def __init__(self, stream: TextIO) -> None:
        super().__init__(logging.WARNING)
        self.stream = stream
        self.live = stream.isatty()
        self.status_shown = False

    def status(self, text: str) -> None:
        if self.live:
            columns = shutil.get_terminal_size().columns
            self.stream.write(f"\r\x1b[K{_clean(text)[: max(0, columns - 1)]}")
            self.stream.flush()
            self.status_shown = True

    def clear(self) -> None:
        if self.status_shown:
            self.stream.write("\r\x1b[K")
            self.stream.flush()
            self.status_shown = False

    def say(self, message: str) -> None:
        self.clear()
        self.stream.write(f"fastenough: {_clean(message[:500])}\n")
        self.stream.flush()

    def emit(self, record: logging.LogRecord) -> None:
        self.say(record.getMessage())


def _load(navigator: Navigator, url: str, terminal: _Terminal) -> dict[str, Any] | None:
    """Load ``url`` and the refreshes it asks for; the last page event."""
    page: dict[str, Any] | None = None
    events = navigator.load(url)
    refreshes = 0
    with selectors.DefaultSelector() as selector:
        selector.register(navigator, selectors.EVENT_READ)
        while True:
            for event in events:
                kind = event["type"]
                if kind == "page":
                    page = event
                    if event["error"]:
                        terminal.say(event["error"])
                elif kind == "progress":
                    size = f" {event['done'] // 1024} KiB" if event["done"] else ""
                    terminal.status(f"loading {_short(event['url'])}{size}")
                elif kind in ("failed", "refused"):
                    terminal.say(f"{_short(event['url'])}: {event['message']}")
            wait = navigator.timeout()
            if not navigator.loading:
                if (
                    wait is None
                    or wait > _MAX_REFRESH_DELAY
                    or refreshes >= _MAX_REFRESHES
                ):
                    return page
                refreshes += 1
                selector.select(wait)
            else:
                selector.select(wait)
            events = navigator.handle()


def _color_depth(environ: dict[str, str]) -> str:
    if environ.get("NO_COLOR"):
        return "none"
    if environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return "truecolor"
    term = environ.get("TERM", "")
    if term in ("", "dumb"):
        return "none"
    return "256" if "256" in term else "16"


def run(
    source: str,
    *,
    screenshot: str | None = None,
    columns: int | None = None,
    color: str | None = None,
    images: str | None = None,
    width: int = 1024,
    height: int = 768,
    full_page: bool = False,
    fonts: str = "system",
    no_sandbox: bool = False,
    color_scheme: str = "light",
    colors: str = "page",
) -> int:
    """Print the page as text, or with ``screenshot`` write a PNG.

    ``color_scheme`` is ``"light"``, ``"dark"`` or ``"terminal"``: dark when
    the terminal's background is, light when unknown or there is none to ask
    (a pipe, or ``screenshot``). ``colors="terminal"`` draws text with the
    terminal's own colours (:mod:`~fastenough.ui.term.colors`).
    ``fonts`` is ``"system"`` (the installed fonts) or ``"bitmap"`` (the
    built-in Spleen font); it applies to ``screenshot`` only, as text mode
    measures in cells.

    Returns 0 when the page loaded, else 1 (also for an HTTP error status,
    whose page is still written).
    """
    terminal = _Terminal(sys.stderr)
    logger = logging.getLogger("fastenough")
    logger.addHandler(terminal)
    propagate, logger.propagate = logger.propagate, False
    try:
        return _run(
            source,
            terminal,
            screenshot=screenshot,
            columns=columns,
            color=color,
            images=images,
            width=width,
            height=height,
            full_page=full_page,
            fonts=fonts,
            no_sandbox=no_sandbox,
            color_scheme=color_scheme,
            colors=colors,
        )
    except KeyboardInterrupt:
        terminal.say("interrupted")
        return 130
    finally:
        terminal.clear()
        logger.removeHandler(terminal)
        logger.propagate = propagate


def _run(
    source: str,
    terminal: _Terminal,
    *,
    screenshot: str | None,
    columns: int | None,
    color: str | None,
    images: str | None,
    width: int,
    height: int,
    full_page: bool,
    fonts: str,
    no_sandbox: bool,
    color_scheme: str,
    colors: str,
) -> int:
    from fastenough.driver import InProcessPages  # loads the engine

    try:
        url = _target(source)
    except (OSError, ValueError) as error:
        terminal.say(str(error))
        return 1
    abilities = None
    if screenshot is None:
        if color_scheme == "terminal" or colors == "terminal":
            abilities = _ask_terminal()
        columns = columns or shutil.get_terminal_size().columns or 80
        size = {"width": columns * 8, "height": 720}
    else:
        size = {"width": width, "height": height}
    if color_scheme == "terminal":
        color_scheme = "dark" if abilities and abilities.dark else "light"
    size["color_scheme"] = color_scheme
    system_fonts = screenshot is not None and fonts == "system"
    check = None
    sandbox = None
    if no_sandbox:
        terminal.say("warning: --no-sandbox: the page runs unprotected")
    else:
        terminal.status("starting the engine")
        sandbox, why = _sandbox_pages(fonts=system_fonts, **size)
        if sandbox is None:
            check = _refuse(why)
    if sandbox is not None:
        pages: Any = sandbox
    elif system_fonts:
        from fastenough.renderer import SystemFontSource

        pages = InProcessPages(fonts=SystemFontSource(), **size)
    else:
        pages = InProcessPages(**size)
    navigator = Navigator(Session(), pages, check=check, save=False)
    try:
        event = _load(navigator, url, terminal)
        if event is None:
            return 1
        ok = not event["error"] and event["status"] < 400
        if event["status"] >= 400 and not event["error"]:
            terminal.say(f"HTTP status {event['status']}")
        terminal.status("rendering")
        try:
            if screenshot is None:
                background = None
                if colors == "terminal":
                    background = (abilities and abilities.background) or (0, 0, 0)
                _dump(navigator.page, terminal, columns, color, images, background)
            else:
                _screenshot(
                    navigator.page, terminal, screenshot, width, height, full_page
                )
        except BrokenPipeError:
            # The reader went away, as with ``| head``. Python would complain
            # again when it flushes standard output at exit.
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except Exception as error:  # noqa: BLE001 - a page must not show a traceback
            terminal.say(f"cannot render: {type(error).__name__}: {error}")
            return 1
        return 0 if ok else 1
    finally:
        navigator.close()
        if sandbox is not None:
            sandbox.close()


def _dump(
    page: Any,
    terminal: _Terminal,
    columns: int,
    color: str | None,
    images: str | None,
    background: tuple[int, int, int] | None,
) -> None:
    """Print the page; with ``background``, in the terminal's colours."""
    tty = sys.stdout.isatty()
    depth = color or (_color_depth(dict(os.environ)) if tty else "none")
    if images is None:
        images = "halfblocks" if tty and depth != "none" else "alt"
    data = page.frame_cells(columns, None, images=images)
    if data["truncated"]:
        terminal.say("warning: the page is too large; the output is cut short")
    grid = TextGrid.from_data(data)
    if depth != "none":
        if background is None:
            _page_colors(grid)
        else:
            _terminal_colors(grid, background)
    if depth == "none":
        text = grid.to_string(references=True)
    else:
        text = grid.to_ansi(depth, references=True)
    terminal.clear()
    encoding = sys.stdout.encoding or "utf-8"
    # A terminal that cannot write a character gets a question mark.
    sys.stdout.write(text.encode(encoding, "replace").decode(encoding) + "\n")
    sys.stdout.flush()


def _ask_terminal() -> Capabilities | None:
    """What the terminal says about itself, or ``None`` in a pipe."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        return detect(0, 1).capabilities
    except Exception:  # noqa: BLE001 - termios.error is not an OSError
        return None


def _terminal_colors(grid: TextGrid, background: tuple[int, int, int]) -> None:
    """Draw with the terminal's own colours."""
    canvas = (255, 255, 255) if grid.canvas is None else grid.canvas
    colors = TerminalColors(background, canvas)
    for row in grid.rows:
        for index, cell in enumerate(row):
            fg, bg = colors.adapt(cell.char, cell.fg, cell.bg)
            if (fg, bg) != (cell.fg, cell.bg):
                row[index] = replace(cell, fg=fg, bg=bg)


def _page_colors(grid: TextGrid) -> None:
    """Draw unset colours as a browser would: white background, black text.

    The renderer's text mode leaves those two unset, which on a dark terminal
    would put the page's dark text on the terminal's dark background.
    """
    for row in grid.rows:
        for index, cell in enumerate(row):
            if cell.fg is None or cell.bg is None:
                row[index] = replace(
                    cell,
                    fg=(0, 0, 0) if cell.fg is None else cell.fg,
                    bg=(255, 255, 255) if cell.bg is None else cell.bg,
                )


def _screenshot(
    page: Any,
    terminal: _Terminal,
    path: str,
    width: int,
    height: int,
    full_page: bool,
) -> None:
    frame = page.frame_pixels(
        width, height, full_page=full_page, max_height=_MAX_PAGE_HEIGHT
    )
    if full_page and frame["content_height"] > frame["height"]:
        terminal.say(f"warning: the page is cut at {frame['height']} pixels")
    write_png((frame["width"], frame["height"], frame["rgba"]), path)
