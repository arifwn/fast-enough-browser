"""Hostile-input and scaling tests for SVG gradients, clip paths, and opacity (step 6i-1)."""

from __future__ import annotations

import gc
import subprocess
import sys
import time
import tracemalloc

import pytest

from fastenough import dom, renderer

_OS_PEAK_SCRIPT = """
import resource, sys
from fastenough import dom, renderer
w, h = int(sys.argv[1]), int(sys.argv[2])
page = renderer.Page(
    dom.parse(sys.stdin.read()), viewport_width=w, viewport_height=h
)
target = renderer.RasterBackend(w, h)
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
page.paint(target)
after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print((after - before) * (1 if sys.platform == "darwin" else 1024))
"""


def _paint_once(html: str, width: int = 80, height: int = 80) -> bytes:
    doc = dom.parse(html)
    page = renderer.Page(doc, viewport_width=width, viewport_height=height)
    buf = renderer.RasterBackend(width, height)
    page.paint(buf)
    return bytes(buf.rgba)


def _best_two_sizes(
    make_html,
    small_n: int,
    large_n: int,
    width: int = 80,
    height: int = 80,
    runs: int = 3,
    *,
    use_os_rss: bool = False,
) -> tuple[float, float, int]:
    small_html = make_html(small_n)
    large_html = make_html(large_n)
    small_doc = dom.parse(small_html)
    large_doc = dom.parse(large_html)
    best_small: float | None = None
    best_large: float | None = None
    gc.disable()
    try:
        for _ in range(runs):
            for doc, is_small in ((small_doc, True), (large_doc, False)):
                gc.collect()
                t0 = time.perf_counter()
                page = renderer.Page(doc, viewport_width=width, viewport_height=height)
                buf = renderer.RasterBackend(width, height)
                page.paint(buf)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if is_small:
                    if best_small is None or dt_ms < best_small:
                        best_small = dt_ms
                elif best_large is None or dt_ms < best_large:
                    best_large = dt_ms
    finally:
        gc.enable()

    if use_os_rss:
        pytest.importorskip("resource")
        proc = subprocess.run(
            [sys.executable, "-c", _OS_PEAK_SCRIPT, str(width), str(height)],
            input=large_html,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        peak = int(proc.stdout)
    else:
        tracemalloc.start()
        try:
            page = renderer.Page(
                large_doc, viewport_width=width, viewport_height=height
            )
            buf = renderer.RasterBackend(width, height)
            page.paint(buf)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

    assert best_small is not None
    assert best_large is not None
    return best_small, best_large, peak


@pytest.mark.slow
def test_hostile_10000_gradient_stops_scaling_and_memory() -> None:
    def make_html(n: int) -> str:
        stops = "".join(
            f'<stop offset="{i / max(1, n - 1):.6f}" '
            f'stop-color="rgb({i % 256},{(i * 3) % 256},{(i * 7) % 256})"/>'
            for i in range(n)
        )
        return (
            '<body style="margin:0">'
            '<svg width="80" height="80" viewBox="0 0 80 80">'
            f'<defs><linearGradient id="g">{stops}</linearGradient></defs>'
            '<rect width="80" height="80" fill="url(#g)"/>'
            "</svg></body>"
        )

    small_ms, large_ms, peak = _best_two_sizes(make_html, 2_500, 10_000)
    assert large_ms < 15_000.0
    assert large_ms < max(small_ms, 1.0) * 6.5
    assert peak < 100 * 1024 * 1024


@pytest.mark.slow
def test_hostile_1000_href_gradient_chain_scaling_and_memory() -> None:
    def make_html(n: int) -> str:
        defs = [
            '<linearGradient id="g0"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient>'
        ]
        for i in range(1, n):
            defs.append(f'<linearGradient id="g{i}" href="#g{i - 1}"/>')
        return (
            '<body style="margin:0">'
            '<svg width="80" height="80" viewBox="0 0 80 80">'
            f"<defs>{''.join(defs)}</defs>"
            f'<rect width="80" height="80" fill="url(#g{n - 1})"/>'
            "</svg></body>"
        )

    small_ms, large_ms, peak = _best_two_sizes(make_html, 250, 1_000)
    assert large_ms < 10_000.0
    assert large_ms < max(small_ms, 1.0) * 6.5
    assert peak < 50 * 1024 * 1024


def test_hostile_gradient_reference_cycles_terminate() -> None:
    cycle = "".join(
        f'<linearGradient id="c{i}" href="#c{(i + 1) % 20}"/>' for i in range(20)
    )
    html = (
        '<body style="margin:0;background:#123456">'
        '<svg width="40" height="40" viewBox="0 0 40 40">'
        f'<defs><linearGradient id="self" href="#self"/>{cycle}</defs>'
        '<rect x="0" y="0" width="20" height="40" fill="url(#self)"/>'
        '<rect x="20" y="0" width="20" height="40" fill="url(#c0)"/>'
        "</svg></body>"
    )
    tracemalloc.start()
    t0 = time.perf_counter()
    try:
        rgba = _paint_once(html, width=40, height=40)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert dt_ms < 2_000.0
    assert peak < 20 * 1024 * 1024
    # Cycles have no stops -> paint none -> underlying body background shows through
    assert rgba[:4] == bytes((0x12, 0x34, 0x56, 255))
    assert rgba[(10 * 40 + 30) * 4 : (10 * 40 + 30) * 4 + 4] == bytes(
        (0x12, 0x34, 0x56, 255)
    )


@pytest.mark.slow
def test_hostile_1000_nested_clip_paths_scaling_and_memory() -> None:
    def make_html(n: int) -> str:
        opens = '<g clip-path="url(#cp)">' * n
        closes = "</g>" * n
        return (
            '<body style="margin:0;background:#fff">'
            '<svg width="64" height="64" viewBox="0 0 64 64">'
            '<defs><clipPath id="cp"><rect x="4" y="4" width="56" height="56"/></clipPath></defs>'
            f'{opens}<rect x="0" y="0" width="64" height="64" fill="#08f"/>{closes}'
            "</svg></body>"
        )

    small_ms, large_ms, peak = _best_two_sizes(
        make_html, 250, 1_000, width=64, height=64
    )
    assert large_ms < 20_000.0
    assert large_ms < max(small_ms, 1.0) * 6.5
    assert peak < 150 * 1024 * 1024


@pytest.mark.slow
def test_hostile_clip_path_on_10000_shapes_scaling_and_memory() -> None:
    def make_html(n: int) -> str:
        rects = "".join(
            f'<rect x="{(i * 7) % 60}" y="{(i * 11) % 60}" width="16" height="16" '
            'fill="#e24" clip-path="url(#cp)"/>'
            for i in range(n)
        )
        return (
            '<body style="margin:0;background:#fff">'
            '<svg width="80" height="80" viewBox="0 0 80 80">'
            '<defs><clipPath id="cp"><circle cx="40" cy="40" r="35"/></clipPath></defs>'
            f"{rects}</svg></body>"
        )

    small_ms, large_ms, peak = _best_two_sizes(
        make_html, 2_500, 10_000, width=80, height=80, runs=2, use_os_rss=True
    )
    assert large_ms < 45_000.0
    assert large_ms < max(small_ms, 1.0) * 6.5
    assert peak < 150 * 1024 * 1024


@pytest.mark.slow
def test_hostile_opacity_on_1000_nested_groups_scaling_and_memory() -> None:
    def make_html(n: int) -> str:
        opens = '<g opacity="0.999">' * n
        closes = "</g>" * n
        return (
            '<body style="margin:0;background:#fff">'
            '<svg width="64" height="64" viewBox="0 0 64 64">'
            f'{opens}<rect x="8" y="8" width="48" height="48" fill="#18f"/>{closes}'
            "</svg></body>"
        )

    small_ms, large_ms, peak = _best_two_sizes(
        make_html, 250, 1_000, width=64, height=64
    )
    assert large_ms < 20_000.0
    assert large_ms < max(small_ms, 1.0) * 6.5
    assert peak < 150 * 1024 * 1024


def _text_page(body: str) -> str:
    return (
        '<body style="margin:0"><svg width="80" height="80" viewBox="0 0 80 80">'
        f"{body}</svg></body>"
    )


def _text(content: str, attrs: str = "") -> str:
    return _text_page(f'<text y="50" {attrs}>{content}</text>')


def _nested(n: int, attrs: str = "", text: str = "x") -> str:
    return f"<tspan {attrs}>{text}" * n + "</tspan>" * n


def _number_list(name: str, n: int) -> str:
    return f'{name}="{"3 " * n}"'


_CLIP_DEF = '<defs><clipPath id="c"><rect width="9" height="9"/></clipPath></defs>'
_CLIPPED = 'clip-path="url(#c)"'

# name, make_html(n), small n, large n, peak MiB
_TEXT_CASES = [
    ("characters", lambda n: _text("a" * n), 25_000, 100_000, 130),
    ("nested_tspans", lambda n: _text(_nested(n)), 2_500, 10_000, 40),
    ("sibling_tspans", lambda n: _text("<tspan>x</tspan>" * n), 2_500, 10_000, 40),
    (
        "x_list",
        lambda n: _text("a" * n, _number_list("x", n)),
        25_000,
        100_000,
        150,
    ),
    (
        "rotate_list",
        lambda n: _text("a" * n, _number_list("rotate", n)),
        25_000,
        100_000,
        150,
    ),
    (
        "text_length_1e9",
        lambda n: _text("a" * n, 'textLength="1e9"'),
        25_000,
        100_000,
        130,
    ),
    ("text_length_0", lambda n: _text("a" * n, 'textLength="0"'), 25_000, 100_000, 130),
    (
        "font_size_1e6px",
        lambda n: _text("a" * n, 'font-size="1000000px"'),
        2_500,
        10_000,
        40,
    ),
    ("nested_rotate", lambda n: _text(_nested(n, 'rotate="5"')), 2_500, 10_000, 40),
    (
        "nested_text_length",
        lambda n: _text(_nested(n, 'textLength="50"')),
        2_500,
        10_000,
        40,
    ),
    (
        "nested_stretched_text_length",
        lambda n: _text(_nested(n, 'textLength="50" lengthAdjust="spacingAndGlyphs"')),
        2_500,
        10_000,
        40,
    ),
    (
        "sibling_stretched_text_length",
        lambda n: _text(
            '<tspan textLength="5" lengthAdjust="spacingAndGlyphs">x</tspan>' * n
        ),
        2_500,
        10_000,
        40,
    ),
    (
        "nested_clipped_tspans",
        lambda n: _text_page(f'{_CLIP_DEF}<text y="50">{_nested(n, _CLIPPED)}</text>'),
        2_500,
        10_000,
        60,
    ),
    (
        "clip_text_referenced_often",
        lambda n: _text_page(
            f'<defs><clipPath id="c"><text y="50">{"a" * n}</text></clipPath></defs>'
            + '<rect width="9" height="9" clip-path="url(#c)"/>' * 20
        ),
        500,
        2_000,
        60,
    ),
]


# tracemalloc makes a traced paint of much text take minutes, so the peak is
# the process's own, its high-water mark reset after parsing (Linux).
_TEXT_PEAK_SCRIPT = """
import sys
from fastenough import dom, renderer

def status(key):
    for line in open("/proc/self/status"):
        if line.startswith(key):
            return int(line.split()[1]) * 1024

document = dom.parse(sys.stdin.read())
with open("/proc/self/clear_refs", "w") as f:
    f.write("5")
before = status("VmRSS:")
page = renderer.Page(document, viewport_width=80, viewport_height=80)
page.paint(renderer.RasterBackend(80, 80))
print(status("VmHWM:") - before)
"""


def _text_peak_bytes(html: str) -> int:
    if not sys.platform.startswith("linux"):
        pytest.skip("the peak is read from /proc")
    proc = subprocess.run(
        [sys.executable, "-c", _TEXT_PEAK_SCRIPT],
        input=html,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return int(proc.stdout)


@pytest.mark.slow
@pytest.mark.parametrize(
    ("make_html", "small_n", "large_n", "peak_mib"),
    [case[1:] for case in _TEXT_CASES],
    ids=[case[0] for case in _TEXT_CASES],
)
def test_hostile_svg_text_scaling_and_memory(
    make_html, small_n: int, large_n: int, peak_mib: int
) -> None:
    times = []
    docs = [dom.parse(make_html(n)) for n in (small_n, large_n)]
    for doc in docs:
        gc.collect()
        t0 = time.perf_counter()
        page = renderer.Page(doc, viewport_width=80, viewport_height=80)
        page.paint(renderer.RasterBackend(80, 80))
        times.append((time.perf_counter() - t0) * 1000.0)
    small_ms, large_ms = times
    assert large_ms < 40_000.0
    assert large_ms < max(small_ms, 100.0) * 6.5

    assert _text_peak_bytes(make_html(large_n)) < peak_mib * 1024 * 1024
