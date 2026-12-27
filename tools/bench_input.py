"""Benchmark how fast a scroll input reaches the screen.

The window runs against the fake compositor of ``tests/ui/wayland`` and the
terminal shell on a pseudo-terminal. Each input of a burst (touchpad: small
steps at 120 Hz; wheel: a notch at 20 Hz; a scroll bar drag) has a target
scroll position. Its latency is the time until the first commit (terminal:
the first write) that shows at least that much; the lag is how far behind the
asked position a commit is.

On the generated page the shown position is read from the committed pixels
(each 20 px row has its own colour), so it does not rely on the browser's
own bookkeeping. On other pages the browser is asked.

    .venv/bin/python tools/bench_input.py [--window] [--terminal]
        [--page generated|slow|arrival|PATH] [--scale 1,2]
        [--inputs touchpad,wheel,bar]
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ROWS = 2000
ROW = 20  # CSS px
BLUE = 231  # marks a row's colour
BURST = 1.5  # seconds of input


def coded_page() -> bytes:
    rows = "".join(
        f'<div style="height:{ROW}px;background:rgb({16 + i % 200},{16 + i // 200},'
        f'{BLUE})"></div>'
        for i in range(ROWS)
    )
    return f"<!doctype html><title>bench</title><body style='margin:0'>{rows}".encode()


def arrival_page() -> bytes:
    """An image with no given size, which makes a new layout when it comes."""
    page = coded_page().decode()
    return page.replace(
        "<body style='margin:0'>", "<body style='margin:0'><img src=i>"
    ).encode()


@contextlib.contextmanager
def served(body: bytes, delay: float):
    """A server with ``body`` at ``/`` and an image that takes ``delay``."""
    from fastenough.renderer import encode_png

    png = encode_png(1, 40, bytes([0, 0, 0, 255]) * 40)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            data, kind = body, "text/html"
            if self.path == "/i":
                time.sleep(delay)
                data, kind = png, "image/png"
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()


def report(label: str, inputs: list, shown: list, blank: list[float]) -> None:
    """``inputs``: (time, target); ``shown``: (time, position)."""
    latencies, missed = [], 0
    for at, target in inputs:
        for when, position in shown:
            if when >= at and position >= target - 1.0:
                latencies.append((when - at) * 1000)
                break
        else:
            missed += 1
    lags = []
    for when, position in shown:
        asked = [t for at, t in inputs if at <= when]
        if asked and when <= inputs[-1][0] + 0.001:
            lags.append(max(0.0, asked[-1] - position))
    during = sum(1 for when, _ in shown if inputs[0][0] <= when <= inputs[-1][0])
    if not latencies:
        print(f"{label:34} nothing shown ({missed} inputs)")
        return
    latencies.sort()
    print(
        f"{label:34} latency ms median {statistics.median(latencies):7.1f} "
        f"p95 {latencies[int(0.95 * (len(latencies) - 1))]:7.1f} "
        f"max {latencies[-1]:7.1f} | lag px max {max(lags, default=0):6.0f} | "
        f"{during:3} frames in burst | blank max {max(blank, default=0):.0%}"
        + (f" | {missed} never shown" if missed else "")
    )


# The window


def sized(harness: type, url: str, width: int, height: int, **options: object):
    """``harness`` with a window of another size than the tests'."""
    from tests.ui.wayland import test_browser

    made = test_browser.WaylandBrowser

    def browser(*args, **kwargs):
        return made(*args, **{**kwargs, "width": width, "height": height})

    test_browser.WaylandBrowser = browser
    try:
        return harness(url, **options)
    finally:
        test_browser.WaylandBrowser = made


def window_run(
    args: argparse.Namespace,
    url: str,
    label: str,
    kind: str,
    scale: float,
    pages: object = None,
) -> None:
    from fastenough.ui.wayland._scrollbar import bars
    from fastenough.ui.wayland.browser import BAR_HEIGHT, MARGIN
    from tests.ui.wayland.test_browser import Harness

    coded = not args.page_is_file
    options = {} if pages is None else {"pages": pages}
    commits: list[tuple[float, float]] = []
    blank: list[float] = []
    it = sized(Harness, url, args.width, args.height, **options)
    screen = it.screen
    try:
        last = [time.monotonic()]
        original = screen._commit

        def commit() -> None:
            original()
            if not screen.attached and screen.commits:
                now = time.monotonic()
                last[0] = now
                if coded:
                    read = decode()
                    if read is not None:
                        commits.append((now, read[0]))
                        blank.append(read[1])
                else:
                    shown = getattr(it.browser, "shown_position", None)
                    page = it.browser.page_frame
                    if page is not None:
                        y = shown()[1] if shown else page["scroll_y"]
                        commits.append((now, y))

        def decode() -> tuple[float, float] | None:
            width, height = screen.size
            left = round(MARGIN * scale) + 8
            top = round(MARGIN * scale) + round(BAR_HEIGHT * scale)
            bottom = height - round(MARGIN * scale) - 12
            stride = width * 4
            column = [
                screen.frame[y * stride + left * 4 : y * stride + left * 4 + 4]
                for y in range(top, bottom)
            ]
            white = sum(1 for p in column if p[:3] == b"\xff\xff\xff")
            for start, pixel in enumerate(column):
                if pixel[2] == BLUE:
                    r, g = pixel[0], pixel[1]
                elif pixel[0] == BLUE:
                    r, g = pixel[2], pixel[1]
                else:
                    continue
                index = (g - 16) * 200 + r - 16
                run = 1
                while start + run < len(column) and column[start + run] == pixel:
                    run += 1
                if start:
                    y = index * ROW * scale - start
                else:
                    y = index * ROW * scale + ROW * scale - run
                return y / scale, white / len(column)
            # Nothing of the page: the browser knows where it is.
            position = getattr(it.browser, "shown_position", None)
            if position is None:
                return None
            return position()[1], 1.0

        screen._commit = commit

        def quiet(seconds: float = 1.5, limit: float = 900.0) -> None:
            end = time.monotonic() + limit
            while time.monotonic() < end:
                it.run(0.1)
                if (
                    it.browser.page_frame is not None
                    and time.monotonic() - last[0] >= seconds
                    and not it.browser._page_busy
                ):
                    return
            raise RuntimeError("the page did not settle")

        quiet(*((0.3,) if args.arrival else ()))
        if scale != 1.0:
            screen.send_event(screen.fraction, "preferred_scale", round(120 * scale))
            quiet(*((0.3,) if args.arrival else ()))
        content = it.browser.page_frame["content_height"]
        x, y = args.width - 6, BAR_HEIGHT + 5
        screen.serial += 1
        screen.send_event(
            screen.pointer,
            "enter",
            screen.serial,
            screen.surface,
            (x if kind == "bar" else 100) + MARGIN,
            y + MARGIN,
        )
        screen.send_event(screen.pointer, "frame")
        it.run(0.3)
        commits.clear()
        blank.clear()
        inputs: list[tuple[float, float]] = []
        view = args.height - BAR_HEIGHT
        period = {"touchpad": 1 / 120, "wheel": 1 / 20, "bar": 1 / 120}[kind]
        count = round(BURST / period)
        asked = [0.0]
        (bar,) = bars(
            args.width, view, 1.0, (args.width, content), (0, 0), (True, False)
        )
        if kind == "bar":
            screen.serial += 1
            screen.send_event(screen.pointer, "button", screen.serial, 1, 0x110, 1)
            screen.send_event(screen.pointer, "frame")

        def send(number: int) -> None:
            if kind == "bar":
                along = y - BAR_HEIGHT + (number + 1) * 1.0
                screen.send_event(
                    screen.pointer, "motion", 1, x + MARGIN, along + BAR_HEIGHT + MARGIN
                )
                asked[0] = bar.scroll_at(along - (y - BAR_HEIGHT - bar.start))
            else:
                step = 8.0 if kind == "touchpad" else 53.0
                screen.send_event(
                    screen.pointer, "axis_source", 1 if kind == "touchpad" else 0
                )
                if kind == "wheel":
                    screen.send_event(screen.pointer, "axis_value120", 0, 120)
                screen.send_event(screen.pointer, "axis", 1, 0, step)
                asked[0] += step
            screen.send_event(screen.pointer, "frame")
            inputs.append((time.monotonic(), asked[0]))
            if number + 1 < count:
                due = start + (number + 1) * period
                it.loop.call_later(max(0.0, due - time.monotonic()), send, number + 1)

        start = time.monotonic()
        it.loop.call_soon(send, 0)
        it.run(BURST + 0.2)
        quiet()
        report(label, inputs, commits, blank)
    finally:
        it.close()


def window(args: argparse.Namespace) -> None:
    from tests.ui.wayland.test_browser import Slow

    for scale in args.scale:
        for kind in args.inputs:
            label = f"window {args.name} x{scale:g} {kind}"
            if args.page == "slow":
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder, "p.html")
                    path.write_bytes(coded_page())
                    window_run(args, str(path), label, kind, scale, Slow(0.3))
            elif args.arrival:
                with served(arrival_page(), 1.5) as url:
                    window_run(args, url, label, kind, scale)
            elif args.page == "generated":
                with tempfile.TemporaryDirectory() as folder:
                    path = Path(folder, "p.html")
                    path.write_bytes(coded_page())
                    window_run(args, str(path), label, kind, scale)
            else:
                window_run(args, args.page, label, kind, scale)


# The terminal

_WRAPPER = """
import sys, time
from fastenough.sandbox import _pages
delay = float(sys.argv.pop(1))
call = _pages.SandboxPage._call
def slow(self, name, arguments):
    if name in ("frame_cells", "frame_pixels"):
        time.sleep(delay)
    return call(self, name, arguments)
_pages.SandboxPage._call = slow
from fastenough.browser import main
sys.exit(main(["--shell", "terminal", *sys.argv[1:]]))
"""


def terminal_run(
    args: argparse.Namespace, path: str, label: str, kind: str, delay: float
) -> None:
    from tests.ui.conftest import Pty
    from tests.ui.test_terminal_shell import _SEQUENCE

    pty = Pty(40, 100)
    env = dict(os.environ, TERM="xterm", NO_COLOR="1", HOME="/nonexistent")
    for name in ("TMUX", "TERM_PROGRAM", "COLORTERM"):
        env.pop(name, None)
    env["LC_ALL"] = "C.UTF-8"
    env["XDG_STATE_HOME"] = tempfile.mkdtemp()
    child = subprocess.Popen(
        [sys.executable, "-c", _WRAPPER, str(delay), path],
        stdin=pty.slave,
        stdout=pty.slave,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    screen = [[" "] * 120 for _ in range(60)]
    cursor = [0, 0]
    tail = [""]
    shown: list[tuple[float, float]] = []
    blank: list[float] = []
    writes: list[float] = []  # when the terminal was written to

    def feed(data: bytes, when: float) -> None:
        text = tail[0] + data.decode("utf-8", "replace")
        cut = text.rfind("\x1b")
        if cut >= 0 and len(text) - cut < 20 and not _SEQUENCE.fullmatch(text[cut:]):
            text, tail[0] = text[:cut], text[cut:]
        else:
            tail[0] = ""
        for match in _SEQUENCE.finditer(text):
            parameters, final, plain = match.groups()
            row, column = cursor
            if plain is not None:
                for char in plain:
                    if char >= " " and row < 60 and column < 120:
                        screen[row][column] = char
                        column += 1
                cursor[1] = column
            elif final == "H":
                numbers = [int(n or 1) for n in parameters.split(";")]
                cursor[0], cursor[1] = [n - 1 for n in [*numbers, 1, 1][:2]]
            elif final == "G":
                cursor[1] = int(parameters or 1) - 1
            elif final == "J":
                for line in screen:
                    line[:] = [" "] * 120
            elif final == "K":
                screen[row] = [" "] * 120
        # Without the last column, which is the scroll bar.
        page = ["".join(screen[r][:99]) for r in range(1, 39)]
        blank.append(sum(1 for row in page if not row.strip()) / len(page))
        for offset, line in enumerate(page):
            found = re.match(r"row (\d{4})", line)
            if found:
                shown.append((when, int(found[1]) - offset))
                return

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return
            data = pty.read(min(left, 0.002))
            if data:
                writes.append(time.monotonic())
                feed(data, writes[-1])

    try:
        pty.read_until(b"\x1b[c", timeout=30)
        pty.send(b"\x1b[?62c")
        end = time.monotonic() + 60
        while not shown and time.monotonic() < end:
            pump(0.2)
        pump(1.0)
        shown.clear()
        blank.clear()
        inputs: list[tuple[float, float]] = []
        step, period, data = {
            "wheel": (3, 1 / 20, b"\x1b[<65;10;5M"),
            "touchpad": (1, 1 / 60, b"j"),
            "bar": (38, 1 / 8, b"\x1b[6~"),
        }[kind]
        asked = 0.0
        start = time.monotonic()
        for number in range(round(BURST / period)):
            pump(start + number * period - time.monotonic())
            pty.send(data)
            asked += step
            inputs.append((time.monotonic(), asked))
        pump(max(3.0, delay * 10))
        report(label, inputs, shown, blank)
        first = [next((w for w in writes if w >= at), None) for at, _ in inputs]
        waits = sorted(
            (w - at) * 1000 for w, (at, _) in zip(first, inputs, strict=True) if w
        )
        print(
            f"{label:34} first write after an input, ms median "
            f"{statistics.median(waits):.1f} max {waits[-1]:.1f}"
        )
    finally:
        pty.send(b"q")
        deadline = time.monotonic() + 20
        while child.poll() is None and time.monotonic() < deadline:
            pty.read()
        if child.poll() is None:
            child.kill()
            child.wait()
        pty.close()


def terminal(args: argparse.Namespace) -> None:
    lines = "".join(f"<div>row {n:04d}</div>" for n in range(ROWS))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "t.html")
        path.write_text(
            f"<!doctype html><title>bench</title><body style=margin:0>{lines}"
        )
        for delay in (0.0, 0.3):
            for kind, name in (
                ("wheel", "wheel"),
                ("touchpad", "j key"),
                ("bar", "page down"),
            ):
                label = f"terminal cells delay {delay:g} {name}"
                terminal_run(args, str(path), label, kind, delay)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", action="store_true")
    parser.add_argument("--terminal", action="store_true")
    parser.add_argument("--page", default="generated")
    parser.add_argument("--scale", default="1")
    parser.add_argument("--inputs", default="touchpad,wheel,bar")
    parser.add_argument("--width", type=int, default=1100)
    parser.add_argument("--height", type=int, default=750)
    args = parser.parse_args(argv)
    args.scale = [float(s) for s in args.scale.split(",")]
    args.inputs = args.inputs.split(",")
    args.arrival = args.page == "arrival"
    args.page_is_file = args.page not in ("generated", "slow", "arrival")
    args.name = Path(args.page).stem[:12]
    if args.window or not args.terminal:
        window(args)
    if args.terminal or not args.window:
        terminal(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
