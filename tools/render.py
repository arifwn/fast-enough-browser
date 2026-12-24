"""Developer CLI to render an HTML file, a web page or stdin to PNG or text.

.venv/bin/python tools/render.py page.html --png out.png
.venv/bin/python tools/render.py https://example.com/ --png out.png --progress
echo "<p>Hello</p>" | .venv/bin/python tools/render.py - --text
.venv/bin/python tools/render.py page.html --text --progress > page.txt

``--progress`` shows on standard error what the engine is doing, one rewritten
line on a terminal and a line per start elsewhere, and lists the slowest work
at the end.

Subresources are loaded with :mod:`fastenough.net`, and each one that fails is
reported on standard error. A file or stdin may load local files and web ones.
An ``http:`` or ``https:`` URL may not read local files; its encoding comes
from the ``Content-Type`` and its base URL is the one it was redirected to.
One run is one session: cookies and the HTTP cache last until it ends.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import math
import os
import re
import sys
import unicodedata
from pathlib import Path

from fastenough import dom, net, renderer
from fastenough.renderer import terminal
from fastenough.renderer.fonts.metrics import text_cell_width
from fastenough.utils.progress import ProgressEvent, ProgressLog
from fastenough.utils.resource import mime_essence

_MAX_FULL_PAGE_HEIGHT = 16_384
_SHOWN_URL_LENGTH = 70
_SHOWN_ERROR_LENGTH = 200
_SLOWEST = 10
# The engine logs up to 200 characters of a URL.
_DATA_PAYLOAD = re.compile(r"(data:[^,'\"]{0,40}),[^'\"\s]{20,}")


def _clean(text: str) -> str:
    """``text`` without the characters that would steer the terminal."""
    return "".join(
        "?" if unicodedata.category(char)[0] == "C" or char in "\u2028\u2029" else char
        for char in text
    )


def _short_url(url: str) -> str:
    """``url`` cut down for display. A ``data:`` URL can be megabytes long."""
    if url[:5].lower() == "data:":
        head = url[:40].partition(",")[0]
        return _clean(f"{head},... ({len(url)} characters)")
    if len(url) > _SHOWN_URL_LENGTH:
        keep = (_SHOWN_URL_LENGTH - 3) // 2
        url = f"{url[:keep]}...{url[-keep:]}"
    return _clean(url)


def _name(work: str, resource: str | None) -> str:
    return _clean(work) if resource is None else f"{work} {_short_url(resource)}"


def _size(count: int) -> str:
    return f"{count} bytes" if count < 10_000 else f"{count / 1024:.0f} KiB"


def _is_web_url(source: str) -> bool:
    return source.lower().startswith(("http://", "https://"))


def _error_text(error: BaseException) -> str:
    message = str(error)[:_SHOWN_ERROR_LENGTH]
    return _clean(f"{type(error).__name__}: {message}")


class _ProgressDisplay(logging.Handler):
    """Writes progress to ``stream``, and what the engine logs between it."""

    def __init__(self, stream) -> None:
        super().__init__(logging.WARNING)
        self.stream = stream
        self.live = stream.isatty()
        # The running work by id, the innermost one last.
        self.running: dict[int, tuple[ProgressEvent, str]] = {}
        self.drawn = False
        # The bytes of each running fetch, by id.
        self.received: dict[int, int] = {}

    def progress(self, event: ProgressEvent) -> None:
        if event.phase == "end" and event.cached:
            self.say(f"from cache {_short_url(event.resource or '')}")
        if event.work == "fetch" and event.done:
            self.received[event.id] = event.done
        count = self.received.pop(event.id, None) if event.phase == "end" else None
        if not self.live:
            if event.phase == "start":
                self._write(f"{_name(event.work, event.resource)}\n")
            elif count is not None:
                name = _short_url(event.resource or "")
                self._write(f"received {_size(count)} of {name}\n")
            return
        if event.phase == "end":
            self.running.pop(event.id, None)
        else:
            amount = ""
            if event.work == "fetch" and event.done:
                amount = f" {_size(event.done)}"
                if event.total:
                    amount += f" ({100 * event.done // event.total}%)"
            elif event.done is not None:
                if event.total:
                    amount = f" {100 * event.done // event.total}%"
                elif event.done:
                    amount = f" {event.done}"
            self.running[event.id] = (event, amount)
        self._draw()

    def _draw(self) -> None:
        if not self.running:
            self._clear()
            return
        event, amount = next(reversed(self.running.values()))
        try:
            columns = os.get_terminal_size(self.stream.fileno()).columns or 80
        except (OSError, ValueError):
            columns = 80
        # One column short, so that the cursor does not wrap.
        line = _name(event.work, event.resource)
        room = max(0, columns - 1 - len(amount))
        line = line[:room]
        while text_cell_width(line) > room:
            line = line[:-1]
        self.drawn = True
        self._write(f"\r\x1b[K{line}{amount}")

    def _clear(self) -> None:
        if self.drawn:
            self.drawn = False
            self._write("\r\x1b[K")

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()

    def say(self, message: str) -> None:
        """A line of its own, above the progress line."""
        self._clear()
        self._write(f"{_clean(message)}\n")
        if self.live and self.running:
            self._draw()

    def emit(self, record: logging.LogRecord) -> None:
        self.say(_DATA_PAYLOAD.sub(r"\1,...", record.getMessage()))

    def finish(self, log: ProgressLog) -> None:
        """List the slowest work and what failed."""
        self.running.clear()
        self._clear()
        entries = log.slowest(_SLOWEST)
        if entries:
            self._write("slowest, by own time:\n")
            for entry in entries:
                self._write(
                    f"  {entry.own:8.3f}s  {_name(entry.work, entry.resource)}\n"
                )
        failed = [entry for entry in log.entries if entry.error is not None]
        if failed:
            self._write("failed:\n")
            for entry in failed:
                assert entry.error is not None
                self._write(
                    f"  {_name(entry.work, entry.resource)}: "
                    f"{_error_text(entry.error)}\n"
                )

    def close_line(self) -> None:
        """Leave the terminal on a fresh line, after an interrupt."""
        self.running.clear()
        self._clear()


def _parse_cell_size(raw: str) -> tuple[int, int]:
    w_s, sep, h_s = raw.lower().partition("x")
    if not sep or not w_s.isdigit() or not h_s.isdigit():
        raise argparse.ArgumentTypeError(
            f"Invalid --cell-size {raw!r}; expected WxH (e.g. 8x16)"
        )
    w, h = int(w_s), int(h_s)
    if w <= 0 or h <= 0:
        raise argparse.ArgumentTypeError(
            f"--cell-size dimensions must be > 0, got {raw!r}"
        )
    return w, h


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render HTML to PNG or text.")
    parser.add_argument(
        "source",
        metavar="FILE_URL_OR_DASH",
        help="HTML file, http(s) URL or '-' for stdin",
    )
    parser.add_argument("--width", type=int, default=1024, help="Viewport width in px")
    parser.add_argument("--height", type=int, default=768, help="Viewport height in px")
    parser.add_argument("--png", metavar="OUT", help="Output PNG file path")
    parser.add_argument(
        "--fonts",
        choices=("system",),
        help="Use installed system fonts for raster output",
    )
    parser.add_argument(
        "--full-page",
        action="store_true",
        help="Size PNG height to full laid-out content (capped at 16384 px)",
    )
    parser.add_argument("--text", action="store_true", help="Render as plain text")
    parser.add_argument("--columns", type=int, default=80, help="Text mode columns")
    parser.add_argument(
        "--ansi",
        choices=("truecolor", "256", "16", "none"),
        default=None,
        help="Render as ANSI text at the given color depth",
    )
    parser.add_argument(
        "--overflow",
        choices=("grow", "wrap"),
        default="grow",
        help="Text mode overflow mode",
    )
    parser.add_argument(
        "--images",
        choices=(
            "halfblocks",
            "quadrants",
            "sextants",
            "braille",
            "ascii",
            "alt",
            "none",
        ),
        default=None,
        help="Text mode image rendering method",
    )
    parser.add_argument(
        "--terminal",
        choices=("kitty", "iterm2", "sixel"),
        default=None,
        help="Write terminal graphics output to stdout",
    )
    parser.add_argument(
        "--cell-size",
        type=_parse_cell_size,
        default=(8, 16),
        metavar="WxH",
        help="Terminal cell size in pixels (default: 8x16)",
    )
    parser.add_argument(
        "--pixel",
        action="store_true",
        help="In --terminal mode, rasterize the page as one image (ADR 0012 pixel mode)",
    )
    parser.add_argument(
        "--progress",
        action="store_true",
        help="Show on stderr what the engine is doing, and the slowest work",
    )
    parser.add_argument(
        "--encoding",
        metavar="LABEL",
        help=(
            "Character encoding of the input, as an HTTP charset would give it "
            "(for example utf-8). Without it the HTML sniffing rules apply: a BOM "
            "or <meta charset>, else windows-1252."
        ),
    )
    args = parser.parse_args(argv)

    if args.pixel and args.terminal is None:
        parser.error("--pixel requires --terminal")

    display = _ProgressDisplay(sys.stderr) if args.progress else None
    logger = logging.getLogger("fastenough.renderer")
    if display is not None:
        logger.addHandler(display)
        propagate, logger.propagate = logger.propagate, False
    try:
        _render(args, display)
    except KeyboardInterrupt:
        if display is not None:
            display.close_line()
        print("interrupted", file=sys.stderr)
        return 130
    except net.NetworkError as error:
        if display is not None:
            display.close_line()
        print(f"error: {_error_text(error)}", file=sys.stderr)
        return 1
    finally:
        if display is not None:
            logger.removeHandler(display)
            logger.propagate = propagate
    return 0


def _render(args: argparse.Namespace, display: _ProgressDisplay | None) -> None:
    """Do what the parsed command line asks for."""

    def say(message: str) -> None:
        # For work outside the engine, which reports none of it.
        if display is not None:
            display.say(message)

    def warn(message: str) -> None:
        if display is None:
            print(_clean(message), file=sys.stderr)
        else:
            display.say(message)

    log = None if display is None else ProgressLog(display.progress)
    web = _is_web_url(args.source)
    if not web:
        say(f"reading {'standard input' if args.source == '-' else args.source}")
    encoding = args.encoding
    session = net.Session()
    if web:
        response = session.fetch(args.source, progress=log)
        if not response.ok:
            warn(f"warning: HTTP status {response.status} {response.status_text}")
        kind = mime_essence(response.content_type)
        if kind not in (None, "text/html", "application/xhtml+xml"):
            warn(f"warning: the document is {kind}; it is parsed as HTML")
        raw = response.body
        encoding = encoding or response.charset
        page_url = response.url
    elif args.source == "-":
        raw = sys.stdin.buffer.read()
        page_url = None
    else:
        src_path = Path(args.source).resolve()
        raw = src_path.read_bytes()
        page_url = src_path.as_uri()

    # Standard input is the user's own, so it may read local files like a file.
    load = session.loader("file:///" if page_url is None else page_url)
    failures: dict[str, Exception] = {}

    def loader(url: str):
        try:
            return load(url)
        except Exception as error:
            failures[url] = error
            raise

    parse_progress = None
    if log is not None:

        def parse_progress(event: ProgressEvent) -> None:
            # The parser does not know where the page came from.
            log(dataclasses.replace(event, resource=page_url))

    doc = dom.parse_bytes(raw, transport_encoding=encoding, progress=parse_progress)
    page = renderer.Page(
        doc,
        viewport_width=float(args.width),
        viewport_height=float(args.height),
        url=page_url,
        loader=loader,
        fonts=renderer.SystemFontSource(progress=log)
        if args.fonts == "system"
        else None,
        progress=log,
    )

    if args.terminal is not None and not args.pixel:
        grid = renderer.TextBackend(
            columns=args.columns,
            overflow=args.overflow,
            images=args.images or "halfblocks",
        ).render(page)
        out_bytes = terminal.grid_to_terminal(
            grid,
            protocol=args.terminal,
            depth=args.ansi or "truecolor",
            cell_size=args.cell_size,
        )
        say("writing terminal graphics")
        sys.stdout.buffer.write(out_bytes + b"\n")
    elif args.text or args.ansi is not None:
        grid = renderer.TextBackend(
            columns=args.columns, overflow=args.overflow, images=args.images
        ).render(page)
        say("writing text")
        if args.ansi is not None:
            print(grid.to_ansi(depth=args.ansi))
        else:
            print(grid.to_string(references=True))

    if (
        args.png is not None
        or (args.terminal is not None and args.pixel)
        or (not args.text and args.ansi is None and args.terminal is None)
    ):
        buf_w = max(1, args.width)
        buf_h = max(1, args.height)
        if args.full_page:
            content = page.content_size(width=float(buf_w))
            wanted_h = max(1, math.ceil(content.height))
            if wanted_h > _MAX_FULL_PAGE_HEIGHT:
                warning = (
                    f"warning: full-page height {wanted_h}px exceeds "
                    f"{_MAX_FULL_PAGE_HEIGHT}px cap; truncating"
                )
                warn(warning)
                buf_h = _MAX_FULL_PAGE_HEIGHT
            else:
                buf_h = wanted_h
        buf = renderer.RasterBackend(buf_w, buf_h)
        page.paint(buf)
        if args.terminal is not None and args.pixel:
            say("writing terminal graphics")
            img = buf.to_image()
            cw, ch = args.cell_size
            cols = max(1, math.ceil(buf_w / cw))
            rows = max(1, math.ceil(buf_h / ch))
            if args.terminal == "kitty":
                out_bytes = terminal.encode_kitty(img, cols, rows)
            elif args.terminal == "iterm2":
                out_bytes = terminal.encode_iterm2(img, cols, rows)
            else:
                out_bytes = terminal.encode_sixel(img, buf_w, buf_h)
            sys.stdout.buffer.write(out_bytes + b"\n")
        if args.png is not None or (
            not args.text and args.ansi is None and args.terminal is None
        ):
            out_path = args.png or "out.png"
            say(f"writing {out_path}")
            renderer.write_png(buf, out_path)

    if display is None:
        # The renderer logs its images and fonts; a style sheet fails quietly.
        logged = page.image_errors.keys() | page.font_errors.keys()
        for url, error in failures.items():
            if url not in logged:
                warn(f"warning: failed to load {_short_url(url)}: {_error_text(error)}")
    else:
        assert log is not None
        sys.stdout.flush()
        display.finish(log)


if __name__ == "__main__":
    raise SystemExit(main())
