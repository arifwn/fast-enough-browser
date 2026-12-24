"""System fonts in a locked engine process: the index, the bytes, the pixels."""

import importlib.util
import sys
from pathlib import Path

import pytest

from fastenough.driver.page import PageSession
from fastenough.renderer import SystemFontSource
from fastenough.sandbox import EngineError, SandboxPages

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "linux", reason="Linux only"),
]

HOSTILE = str(Path(__file__).with_name("hostile_engine.py"))
HEADERS = [("Content-Type", "text/html; charset=utf-8")]
HTML = (
    b"<style>@font-face{font-family:W;src:local('TestSans Regular'), local(TestSans)}"
    b"body{font-family:TestSans;font-size:24px}p{font-family:W}</style>"
    b"<body>AAB AVA office &#x4E00;<p>AV by local name"
)


def make_fonts(directory):
    path = Path(__file__).parents[1] / "renderer" / "data" / "ttf" / "make.py"
    spec = importlib.util.spec_from_file_location("_sandbox_fonts_make", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    directory.mkdir()
    font = module.make_sample_font()
    (directory / "sample.ttf").write_bytes(font)
    (directory / "pair.ttc").write_bytes(module.build_ttc([font, font]))
    return directory


def frames(make_page):
    page = make_page()
    pixels = page.frame_pixels(400, 200)["rgba"]
    page.find("AVA")
    return pixels, page.frame_cells(60)["rows"]


def compare(fonts_in_process, fonts_for_engine, html):
    def here():
        return PageSession("http://h/", 200, HEADERS, [html], fonts=fonts_in_process)

    pages = SandboxPages(fonts=fonts_for_engine)
    try:
        assert pages.report().sufficient

        def there():
            return pages("http://h/", 200, HEADERS, [html], lambda url: None)

        expected = frames(here)
        assert frames(there) == expected
        return expected
    finally:
        pages.close()


def test_a_locked_engine_draws_system_fonts_as_here(tmp_path):
    directory = make_fonts(tmp_path / "fonts")
    pixels, _ = compare(SystemFontSource([directory]), [directory], HTML)
    default = PageSession("http://h/", 200, HEADERS, [HTML]).frame_pixels(400, 200)
    assert pixels != default["rgba"]


def test_the_fonts_of_this_system_match(tmp_path):
    source = SystemFontSource()
    if not source.faces():
        pytest.skip("no system fonts")
    html = (
        b"<p style='font-family:serif'>Office <b>bold</b> <i>italic</i> "
        b"&#x4E2D;&#x6587; &#x0915; &#x1F600;<p style='font-family:monospace'>code"
    )
    compare(source, True, html)


def test_a_font_file_is_asked_for_once(tmp_path):
    directory = make_fonts(tmp_path / "fonts")
    pages = SandboxPages(fonts=[directory])
    try:
        page = pages("http://h/", 200, HEADERS, [HTML], lambda url: None)
        for width in (400, 300, 500):
            page.frame_pixels(width, 200)
        assert 1 <= len(page._engine._sent_fonts) <= 2
    finally:
        pages.close()


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("font-index", "not in the index"),
        ("font-path", "invalid message"),
        ("font-twice", "twice"),
    ],
)
def test_a_request_outside_the_index_ends_the_engine(tmp_path, mode, message):
    directory = make_fonts(tmp_path / "fonts")
    pages = SandboxPages(
        fonts=[directory],
        call_timeout=10.0,
        _command=[sys.executable, "-I", HOSTILE, mode],
    )
    try:
        page = pages("http://h/", 200, HEADERS, [b"x"], lambda url: None)
        with pytest.raises(EngineError, match=message):
            page.info()
        assert not page._engine.alive
    finally:
        pages.close()
