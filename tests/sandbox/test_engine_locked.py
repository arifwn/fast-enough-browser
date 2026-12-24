"""End-to-end locked engine rendering and hostile checks (ADR 0021)."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fastenough import dom, renderer

_TTF_MAKE = (
    Path(__file__).resolve().parent.parent / "renderer" / "data" / "ttf" / "make.py"
)


def _clean_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in ("PATH", "LANG", "LC_ALL")
    }


def _sample_html() -> str:
    png_bytes = renderer.encode_png(
        4,
        4,
        bytes(
            [
                255,
                0,
                0,
                255,
                0,
                255,
                0,
                255,
                0,
                0,
                255,
                255,
                255,
                255,
                0,
                255,
            ]
            * 4
        ),
    )
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return (
        "<!doctype html>"
        "<html><body style='margin:16px;background:#fff;color:#111'>"
        "<div style='border:3px solid #2a6;padding:12px;width:480px'>"
        "<h1 style='margin:0 0 8px 0;font-size:24px'>AVO Sandbox Check</h1>"
        "<p style='font-family:TestSans,sans-serif;font-size:16px'>"
        "Text with borders, PNG data URL, and inline SVG.</p>"
        f"<img src='data:image/png;base64,{b64}' width='32' height='32' "
        "style='border:2px solid #000'>"
        "<svg width='48' height='48' viewBox='0 0 48 48'>"
        "<rect x='2' y='2' width='44' height='44' fill='#eee' stroke='#333'/>"
        "<circle cx='24' cy='24' r='16' fill='#36c'/>"
        "</svg>"
        "</div></body></html>"
    )


def _load_sample_ttf_bytes() -> bytes:
    spec = importlib.util.spec_from_file_location("_sandbox_ttf_make", _TTF_MAKE)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.make_sample_font()


def _render_unlocked(html: str, *, use_ttf: bool) -> bytes:
    doc = dom.parse(html)
    if use_ttf:
        font = renderer.TrueTypeFont.from_bytes(_load_sample_ttf_bytes())

        class _Face:
            family = font.family
            weight = font.weight
            width = font.width
            style = "normal"

            def open(self):  # type: ignore[no-untyped-def]
                return font

            def has_character(self, cp: int) -> bool:
                return font.glyph_id(cp) != 0

        class _Source:
            def faces(self) -> tuple[_Face, ...]:
                return (_Face(),)

        page = renderer.Page(
            doc, viewport_width=1024, viewport_height=768, fonts=_Source()
        )
        backend = renderer.RasterBackend(1024, 768, fonts=page.measurer)
    else:
        page = renderer.Page(doc, viewport_width=1024, viewport_height=768)
        backend = renderer.RasterBackend(1024, 768)
    page.paint(backend)
    return backend.to_image().rgba


def _run_locked_render(html: str, *, use_ttf: bool) -> tuple[bytes, dict[str, float]]:
    child_code = (
        "import importlib.util, json, sys, time\n"
        "from fastenough import dom, renderer, sandbox\n"
        f"use_ttf = {use_ttf!r}\n"
        "t0 = time.perf_counter()\n"
        "sandbox.prepare_engine()\n"
        "font_source = None\n"
        "if use_ttf:\n"
        f"    spec = importlib.util.spec_from_file_location('_m', {str(_TTF_MAKE)!r})\n"
        "    mod = importlib.util.module_from_spec(spec)\n"
        "    spec.loader.exec_module(mod)\n"
        "    font = renderer.TrueTypeFont.from_bytes(mod.make_sample_font())\n"
        "    class _Face:\n"
        "        family = font.family\n"
        "        weight = font.weight\n"
        "        width = font.width\n"
        "        style = 'normal'\n"
        "        def open(self): return font\n"
        "        def has_character(self, cp): return font.glyph_id(cp) != 0\n"
        "    class _Source:\n"
        "        def faces(self): return (_Face(),)\n"
        "    font_source = _Source()\n"
        "t1 = time.perf_counter()\n"
        "report = sandbox.lock(keep_fds=(0, 1, 2), memory_limit=512 * 1024 * 1024)\n"
        "t2 = time.perf_counter()\n"
        "assert report.sufficient is True, report.not_applied\n"
        "html = sys.stdin.buffer.read().decode('utf-8')\n"
        "doc = dom.parse(html)\n"
        "if font_source is not None:\n"
        "    page = renderer.Page(doc, viewport_width=1024, viewport_height=768, fonts=font_source)\n"
        "    backend = renderer.RasterBackend(1024, 768, fonts=page.measurer)\n"
        "else:\n"
        "    page = renderer.Page(doc, viewport_width=1024, viewport_height=768)\n"
        "    backend = renderer.RasterBackend(1024, 768)\n"
        "page.paint(backend)\n"
        "rgba = backend.to_image().rgba\n"
        "t3 = time.perf_counter()\n"
        "sys.stdout.buffer.write(rgba)\n"
        "sys.stdout.buffer.flush()\n"
        "t4 = time.perf_counter()\n"
        "sys.stderr.write(json.dumps({\n"
        "    'prepare_s': t1 - t0,\n"
        "    'lock_s': t2 - t1,\n"
        "    'render_s': t3 - t2,\n"
        "    'write_s': t4 - t3,\n"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", child_code],
        input=html.encode("utf-8"),
        capture_output=True,
        env=_clean_env(),
        close_fds=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    timings = json.loads(proc.stderr.decode("utf-8"))
    return proc.stdout, timings


@pytest.mark.parametrize(
    "use_ttf",
    [
        pytest.param(False, id="bitmap"),
        pytest.param(True, id="truetype"),
    ],
)
def test_locked_child_renders_exact_pixels(
    use_ttf: bool, record_property: pytest.RecordProperty
) -> None:
    html = _sample_html()
    expected = _render_unlocked(html, use_ttf=use_ttf)

    locked_pixels, timings = _run_locked_render(html, use_ttf=use_ttf)
    record_property("timings", timings)

    assert len(locked_pixels) == 1024 * 768 * 4
    assert locked_pixels == expected


def test_hostile_lazy_import_fails_cleanly_with_import_error() -> None:
    code = (
        "import json, sys\n"
        "from fastenough import dom, sandbox\n"
        "sandbox.prepare_engine()\n"
        "assert 'fastenough.dom.serialize' not in sys.modules\n"
        "assert 'fastenough.renderer.terminal' not in sys.modules\n"
        "report = sandbox.lock(keep_fds=(0, 1, 2))\n"
        "assert report.sufficient is True\n"
        "doc = dom.parse('<p>hostile</p>')\n"
        "outcomes = {}\n"
        "try:\n"
        "    _ = doc.document_element.outer_html\n"
        "    outcomes['dom_serialize'] = 'ALLOWED'\n"
        "except ImportError as exc:\n"
        "    outcomes['dom_serialize'] = f'{type(exc).__name__}:{exc}'\n"
        "try:\n"
        "    import fastenough.renderer.terminal\n"
        "    outcomes['terminal'] = 'ALLOWED'\n"
        "except ImportError as exc:\n"
        "    outcomes['terminal'] = f'{type(exc).__name__}:{exc}'\n"
        "print(json.dumps(outcomes))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=_clean_env(),
        close_fds=True,
        timeout=30,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    outcomes = json.loads(proc.stdout)
    assert outcomes["dom_serialize"].startswith(
        ("ModuleNotFoundError:", "ImportError:")
    )
    assert outcomes["terminal"].startswith(("ModuleNotFoundError:", "ImportError:"))


def test_hostile_memory_limit_raises_memory_error() -> None:
    code = (
        "import json\n"
        "from fastenough import sandbox\n"
        "sandbox.prepare_engine()\n"
        "report = sandbox.lock(keep_fds=(0, 1, 2), memory_limit=200 * 1024 * 1024)\n"
        "assert report.sufficient is True\n"
        "try:\n"
        "    _ = bytearray(1024 * 1024 * 1024)\n"
        "    outcome = 'ALLOWED'\n"
        "except MemoryError:\n"
        "    outcome = 'MemoryError'\n"
        "print(json.dumps({'outcome': outcome}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=_clean_env(),
        close_fds=True,
        timeout=30,
        check=False,
    )

    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["outcome"] == "MemoryError"
