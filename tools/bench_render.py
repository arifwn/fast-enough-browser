"""Benchmark HTML parse, CSS cascade, renderer layout, and text rendering.

Generates a large synthetic page (thousands of paragraphs, lists, links, and
inline styling) and times each stage separately, best of three runs.

    .venv/bin/python tools/bench_render.py
"""

from __future__ import annotations

import argparse
import cProfile
import io
import pstats
import time

from fastenough import css, dom, renderer
from fastenough.css.media import MediaContext
from fastenough.renderer.boxes import build_box_tree
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.layout.block import layout_block_tree

RUNS = 3


def generate_page_html(sections: int = 800) -> str:
    """Generate a large deterministic HTML page with varied content."""
    parts = [
        "<!doctype html><html><head><style>",
        "body { margin: 8px; }",
        ".card { margin: 12px 0; padding: 8px; }",
        ".lead { color: #224466; }",
        "em { font-style: italic; } strong { font-weight: 700; }",
        "</style></head><body>",
    ]
    for i in range(sections):
        parts.append(
            f'<section class="card">'
            f"<h2>Section {i}</h2>"
            f'<p class="lead">This is <strong>paragraph {i}</strong> with '
            f'<em>styled inline</em> text and a <a href="/item/{i}">link {i}</a> '
            f"that wraps across columns in text mode.</p>"
            f"<ul><li>First item {i}</li><li>Second item {i}</li></ul>"
            f"</section>"
        )
    parts.append("</body></html>")
    return "".join(parts)


def _walk_elements(doc: dom.Document) -> list[dom.Element]:
    out: list[dom.Element] = []
    root = doc.document_element
    if root is None:
        return out
    stack = [root]
    while stack:
        el = stack.pop()
        out.append(el)
        stack.extend(reversed(list(el.element_children())))
    return out


def _best_of(fn, runs: int = RUNS) -> tuple[float, object]:
    best = float("inf")
    result = None
    for _ in range(runs):
        t0 = time.perf_counter()
        result = fn()
        dt = time.perf_counter() - t0
        best = min(best, dt)
    return best, result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark renderer pipeline.")
    parser.add_argument("--sections", type=int, default=800)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args(argv)

    html = generate_page_html(args.sections)
    print(f"Page: {args.sections} sections, {len(html):,} bytes")

    parse_t, doc = _best_of(lambda: dom.parse(html))
    assert isinstance(doc, dom.Document)
    elements = _walk_elements(doc)
    print(f"Parse:   {parse_t * 1000:7.2f} ms ({len(elements):,} elements)")

    author = css.document_stylesheets(doc)
    ua = css.default_stylesheet()
    media_ctx = MediaContext(width=640.0, height=720.0)

    def run_cascade() -> css.StyleResolver:
        r = css.StyleResolver(user_agent=ua, author=author, media=media_ctx)
        for el in elements:
            r.computed_style(el)
        return r

    cascade_t, resolver = _best_of(run_cascade)
    assert isinstance(resolver, css.StyleResolver)
    print(f"Cascade: {cascade_t * 1000:7.2f} ms")

    measurer = CellMeasurer()

    def run_layout() -> renderer.BlockBox:
        root = build_box_tree(doc, resolver)
        layout_block_tree(root, 640.0, measurer)
        return root

    layout_t, _ = _best_of(run_layout)
    print(f"Layout:  {layout_t * 1000:7.2f} ms")

    page = renderer.Page(doc, resolver=resolver)
    # Warm layout cache once for pure TextBackend rendering measurement
    page.layout(width=640.0, measurer=measurer)
    backend = renderer.TextBackend(columns=80)

    def run_text() -> str:
        return backend.render(page).to_string()

    text_t, rendered = _best_of(run_text)
    assert isinstance(rendered, str)
    print(f"Text:    {text_t * 1000:7.2f} ms ({len(rendered):,} chars)")

    if args.profile or layout_t > cascade_t or text_t > cascade_t:
        print("\nProfiling layout + text render:")
        prof = cProfile.Profile()
        prof.enable()
        run_layout()
        run_text()
        prof.disable()
        s = io.StringIO()
        pstats.Stats(prof, stream=s).sort_stats("tottime").print_stats(15)
        print(s.getvalue())

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
