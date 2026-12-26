"""Benchmark scrolling a long page: the first frame and the scrolled ones.

The page has text, lists and small tables; frames come from ``PageSession``, as
a window asks for them (1100x750 CSS px, scrolled by 40 px).

    .venv/bin/python tools/bench_scroll.py [--sections N] [--steps N] [--cells]
"""

from __future__ import annotations

import argparse
import statistics
import time

from fastenough import renderer
from fastenough.driver.page import PageSession

WIDTH, HEIGHT = 1100, 750
STEP = 40.0


def generate_page_html(sections: int = 150) -> bytes:
    style = (
        "body{margin:16px;font:16px sans-serif} h2{color:#224466}"
        "table{border-collapse:collapse;margin:8px 0}"
        "td{border:1px solid #888;padding:2px 8px} a{color:#0645ad}"
    )
    parts = [f"<!doctype html><title>scroll</title><style>{style}</style>"]
    for i in range(sections):
        parts.append(
            f"<h2>Section {i}</h2><p>This is <b>paragraph {i}</b> with "
            f'<em>styled</em> inline text and a <a href="#{i}">link {i}</a> that '
            "goes on long enough to wrap onto a second line of the page, because "
            "a page of one line paragraphs is not a fair one.</p>"
            f"<ul><li>First item {i}</li><li>Second item {i}</li></ul>"
            f"<table><tr><td>Cell {i}</td><td>Value {i * 7}</td></tr>"
            f"<tr><td>Other</td><td>{i * 13}</td></tr></table>"
        )
    return "".join(parts).encode()


def session(html: bytes, fonts: object) -> PageSession:
    return PageSession(
        "about:bench",
        200,
        [("Content-Type", "text/html; charset=utf-8")],
        [html],
        loader=lambda _url: None,
        fonts=fonts,
    )


def measure(
    html: bytes, fonts: object, scale: float, steps: int
) -> tuple[float, float]:
    start = time.perf_counter()
    page = session(html, fonts)
    page.frame_pixels(WIDTH, HEIGHT, scale=scale)
    first = time.perf_counter() - start
    held = page.frame_pixels(WIDTH, HEIGHT, scale=scale)["id"]
    times = []
    for _ in range(steps):
        start = time.perf_counter()
        page.scroll_by(0.0, STEP)
        frame = page.frame_pixels(WIDTH, HEIGHT, scale=scale, base=held)
        held = frame["id"]
        times.append(time.perf_counter() - start)
    return first, statistics.median(times)


def measure_cells(html: bytes, steps: int) -> tuple[float, float]:
    start = time.perf_counter()
    page = session(html, None)
    page.frame_cells(100, 40)
    first = time.perf_counter() - start
    times = []
    for _ in range(steps):
        start = time.perf_counter()
        page.scroll_by(0.0, 48.0)
        page.frame_cells(100, 40)
        times.append(time.perf_counter() - start)
    return first, statistics.median(times)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sections", type=int, default=150)
    parser.add_argument("--steps", type=int, default=5)
    parser.add_argument("--scales", default="1,1.5,2")
    parser.add_argument("--cells", action="store_true", help="cell frames only")
    args = parser.parse_args(argv)
    html = generate_page_html(args.sections)
    if args.cells:
        first, median = measure_cells(html, args.steps)
        print(
            f"cells 100x40: first {first * 1000:7.1f} ms, scroll {median * 1000:6.1f} ms"
        )
        return 0
    for name, fonts in (("bitmap", None), ("system", renderer.SystemFontSource())):
        for scale in (float(s) for s in args.scales.split(",")):
            first, median = measure(html, fonts, scale, args.steps)
            print(
                f"{name:6} scale {scale:<4g} first {first * 1000:7.1f} ms, "
                f"scroll {median * 1000:7.1f} ms"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
