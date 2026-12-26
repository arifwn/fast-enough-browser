"""``fastenough --dump`` and ``fastenough --screenshot``."""

import io
import os
import subprocess
import sys
import time

import pytest

from fastenough import browser
from fastenough.renderer import decode_png
from fastenough.sandbox import LockReport, SandboxPages

linux = pytest.mark.skipif(sys.platform != "linux", reason="no sandbox here")

HTML = [("Content-Type", "text/html; charset=utf-8")]
PAGE = (
    "<title>t</title><p>Hello <a href=next.html>wide <b>world</b></a></p>"
    "<p><a href=https://example.org/>out</a></p>"
)


def browse(capsys, *argv):
    status = browser.main(list(argv))
    captured = capsys.readouterr()
    return status, captured.out, captured.err


@pytest.fixture
def page(tmp_path):
    path = tmp_path / "page.html"
    path.write_text(PAGE)
    return path


def test_dump_prints_text_and_references(capsys, page):
    status, out, err = browse(capsys, "--dump", str(page))
    assert (status, err) == (0, "")
    assert "Hello wide world[1]" in out
    assert out.endswith(
        "References\n\n"
        f"1. {(page.parent / 'next.html').as_uri()}\n"
        "2. https://example.org/\n"
    )
    assert "\x1b" not in out


def test_dump_with_color_keeps_the_references(capsys, page):
    status, out, _ = browse(capsys, "--dump", "--color", "16", str(page))
    assert status == 0
    assert "\x1b[" in out
    assert "[1]" in out
    assert "References\n\n1. " in out


def test_dump_columns(capsys, tmp_path):
    path = tmp_path / "a.html"
    path.write_text("<p>" + "word " * 30)
    _, out, _ = browse(capsys, "--dump", "--columns", "20", str(path))
    assert max(map(len, out.splitlines())) <= 20


@pytest.mark.slow
def test_dump_standard_input_and_data_urls(capsys, monkeypatch):
    stdin = io.TextIOWrapper(io.BytesIO(b"<p>from \x1b]0;x\x07 a pipe"))
    monkeypatch.setattr(sys, "stdin", stdin)
    status, out, _ = browse(capsys, "--dump", "-")
    assert status == 0
    assert "a pipe" in out
    assert "\x1b" not in out
    assert "\x07" not in out
    status, out, _ = browse(capsys, "--dump", "data:text/plain,<i>plain")
    assert status == 0
    assert "<i>plain" in out


def test_missing_file(capsys, tmp_path):
    status, out, err = browse(capsys, "--dump", str(tmp_path / "no.html"))
    assert (status, out) == (1, "")
    assert "no such file" in err


@linux
def test_web_content_runs_in_the_sandbox(capsys, server):
    server.reply("/", b"<p>from the web", headers=HTML)
    status, out, err = browse(capsys, "--dump", server.url + "/")
    assert (status, err) == (0, "")
    assert "from the web" in out
    status, out, err = browse(capsys, "--dump", "--no-sandbox", server.url + "/")
    assert status == 0
    assert "from the web" in out
    assert "unprotected" in err


@linux
@pytest.mark.slow
def test_the_sandbox_output_is_the_same_as_without(capsys, server, tmp_path):
    server.reply("/s.css", b"p { color: #f00 }", headers=[("Content-Type", "text/css")])
    server.reply(
        "/",
        b"<title>t</title><link rel=stylesheet href=s.css><p>red <a href=x>link</a>"
        b"<img src=nothing.png alt=gone><img src='data:image/png,x'>",
        headers=HTML,
    )
    results = []
    for extra in ((), ("--no-sandbox",)):
        png = tmp_path / f"{len(extra)}.png"
        dump = browse(capsys, "--dump", "--color", "256", *extra, server.url + "/")
        shot = browse(capsys, "--screenshot", str(png), *extra, server.url + "/")
        results.append((dump[:2], shot[:2], png.read_bytes()))
    assert results[0] == results[1]


@linux
def test_engine_warnings_are_printed_clean(capsys, tmp_path):
    path = tmp_path / "a.html"
    path.write_text("<img src='data:image/png,&#27;]0;x&#7;'><p>text")
    status, _, err = browse(capsys, "--screenshot", str(tmp_path / "a.png"), str(path))
    assert status == 0
    assert "fastenough: image " in err
    assert "\x1b" not in err
    assert "\x07" not in err


@linux
def test_an_engine_that_dies_is_a_failed_load(capsys, page, monkeypatch):
    def report_then_die(self):
        found = SandboxPages.real_report(self)
        self._spare._process.kill()
        self._spare._process.wait()
        return found

    monkeypatch.setattr(SandboxPages, "real_report", SandboxPages.report, raising=False)
    monkeypatch.setattr(SandboxPages, "report", report_then_die)
    status, out, err = browse(capsys, "--dump", str(page))
    assert (status, out) == (1, "")
    assert "EngineError" in err


def test_without_a_sufficient_lock_only_about_opens(capsys, monkeypatch, server, page):
    weak = LockReport("linux", False, not_applied={"landlock": "not in this kernel"})
    monkeypatch.setattr(SandboxPages, "report", lambda self: weak)
    server.reply("/", b"<p>from the web", headers=HTML)
    for target in (server.url + "/", str(page), "data:text/plain,x"):
        status, out, err = browse(capsys, "--dump", target)
        assert (status, out) == (1, "")
        assert "--no-sandbox" in err
        if sys.platform == "linux":
            assert "not in this kernel" in err
    assert server.requests == []
    status, out, err = browse(capsys, "--dump", "about:blank")
    assert status == 0
    status, out, err = browse(capsys, "--dump", "--no-sandbox", server.url + "/")
    assert status == 0
    assert "from the web" in out
    assert "unprotected" in err


def test_an_error_status_that_is_not_shown(capsys, server, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DOWNLOAD_DIR", str(tmp_path / "dl"))
    headers = [("Content-Type", "application/octet-stream")]
    server.reply("/gone", b"our 404", status=404, headers=headers)
    status, out, err = browse(capsys, "--dump", "--no-sandbox", server.url + "/gone")
    assert (status, out) == (1, "")
    assert "HTTP status 404" in err
    assert not (tmp_path / "dl").exists()


def test_status_follows_the_page(capsys, server):
    server.reply("/gone", b"<p>our 404", status=404, headers=HTML)
    status, out, err = browse(capsys, "--dump", "--no-sandbox", server.url + "/gone")
    assert status == 1
    assert "our 404" in out
    assert "HTTP status 404" in err
    status, out, err = browse(capsys, "--dump", "--no-sandbox", "http://localhost:1/")
    assert status == 1
    assert "Cannot open the page" in out


def test_quick_refreshes_are_followed_but_not_for_ever(capsys, server):
    server.reply(
        "/a", b"<meta http-equiv=refresh content='0;url=b'>first", headers=HTML
    )
    server.reply("/b", b"<p>second", headers=HTML)
    server.reply("/loop", b"<meta http-equiv=refresh content=0>again", headers=HTML)
    _, out, _ = browse(capsys, "--dump", "--no-sandbox", server.url + "/a")
    assert "second" in out
    assert "first" not in out
    status, out, _ = browse(capsys, "--dump", "--no-sandbox", server.url + "/loop")
    assert status == 0
    assert "again" in out
    assert [r[1] for r in server.requests].count("/loop") == 6


def test_what_cannot_be_shown_is_not_saved(capsys):
    status, out, err = browse(capsys, "--dump", "data:application/zip,x")
    assert (status, out) == (1, "")
    assert "cannot show" in err


@pytest.mark.slow
def test_screenshot(capsys, page, tmp_path):
    png = tmp_path / "shot.png"
    status, out, err = browse(
        capsys, "--screenshot", str(png), "--width", "200", "--height", "50", str(page)
    )
    assert (status, out, err) == (0, "", "")
    image = decode_png(png.read_bytes())
    assert (image.width, image.height) == (200, 50)
    page.write_text("<p style='height: 300px'>x")
    status, _, _ = browse(
        capsys,
        "--screenshot",
        str(png),
        "--width",
        "200",
        "--height",
        "50",
        "--full-page",
        str(page),
    )
    assert status == 0
    assert decode_png(png.read_bytes()).height > 300


def test_screenshot_fonts(capsys, tmp_path):
    from fastenough.renderer import SystemFontSource

    if not SystemFontSource().faces():
        pytest.skip("no fonts installed here")
    page = tmp_path / "words.html"
    page.write_text("<p style='font: 20px sans-serif'>Hello, fonts")

    def shot(*options):
        png = tmp_path / "shot.png"
        argv = ["--screenshot", str(png), "--width", "200", "--height", "50"]
        status, _, _ = browse(capsys, *argv, *options, str(page))
        assert status == 0
        return decode_png(png.read_bytes()).rgba

    system = shot()
    assert shot("--fonts", "system") == system
    assert shot("--fonts", "bitmap") != system
    # The engine process gets the same fonts as this one would use.
    assert shot("--no-sandbox") == system


def test_screenshot_that_cannot_be_written(capsys, page, tmp_path):
    status, _, err = browse(capsys, "--screenshot", str(tmp_path), str(page))
    assert status == 1
    assert "cannot render" in err


@pytest.mark.parametrize(
    "argv",
    [
        ["--dump"],
        ["--dump", "--screenshot", "f", "x"],
        ["--dump", "--width", "10", "x"],
        ["--screenshot", "f", "--columns", "10", "x"],
        ["--columns", "10", "x"],
        ["--dump", "--shell", "terminal", "x"],
        ["--dump", "--columns", "0", "x"],
        ["--dump", "--fonts", "system", "x"],
        ["--screenshot", "f", "--images", "braille", "x"],
        ["--dump", "--pixels", "x"],
        ["--screenshot", "f", "--pixels", "x"],
        ["--screenshot", "f", "--fonts", "truetype", "x"],
    ],
)
def test_usage_errors(capsys, argv):
    with pytest.raises(SystemExit) as exc:
        browser.main(argv)
    assert exc.value.code == 2


SCHEME_PAGE = (
    "<style>:root{color-scheme: light dark}"
    "p::after{content: ' day'}"
    "@media (prefers-color-scheme: dark){p::after{content: ' night'}}</style>"
    "<p>It is</p>"
)


@pytest.fixture
def scheme_page(tmp_path, monkeypatch):
    monkeypatch.delenv("FASTENOUGH_COLOR_SCHEME", raising=False)
    path = tmp_path / "scheme.html"
    path.write_text(SCHEME_PAGE)
    return str(path)


@pytest.mark.parametrize(
    ("arguments", "variable", "shown"),
    [
        ((), None, "It is day"),
        (("--color-scheme", "dark"), None, "It is night"),
        # A pipe has no terminal to ask.
        (("--color-scheme", "terminal"), None, "It is day"),
        ((), "dark", "It is night"),
        ((), "", "It is day"),
        (("--color-scheme", "light"), "dark", "It is day"),
    ],
)
def test_dump_color_scheme(
    capsys, monkeypatch, scheme_page, arguments, variable, shown
):
    if variable is not None:
        monkeypatch.setenv("FASTENOUGH_COLOR_SCHEME", variable)
    status, out, _ = browse(capsys, "--dump", *arguments, scheme_page)
    assert status == 0
    assert shown in out


def test_dump_colors(capsys, scheme_page):
    color = ("--dump", "--color", "truecolor", "--color-scheme", "dark")
    _, out, _ = browse(capsys, *color, scheme_page)
    assert "48;2;18;18;18" in out
    _, out, _ = browse(capsys, *color, "--colors", "terminal", scheme_page)
    assert "night" in out
    assert "48;2;" not in out
    # The page's white text stays readable on the terminal, assumed dark.
    assert "38;2;255;255;255" in out


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_screenshot_color_scheme(capsys, tmp_path, scheme_page, scheme):
    path = tmp_path / "shot.png"
    status, _, _ = browse(
        capsys, "--screenshot", str(path), "--color-scheme", scheme, scheme_page
    )
    assert status == 0
    image = decode_png(path.read_bytes())
    expected = b"\x12\x12\x12" if scheme == "dark" else b"\xff\xff\xff"
    assert bytes(image.rgba[-4:-1]) == expected


@pytest.mark.parametrize(
    ("arguments", "variable"),
    [
        (("--dump", "x"), "blue"),
        (("x",), "Dark"),
        (("--dump", "--color-scheme", "blue", "x"), None),
        (("--screenshot", "a.png", "--colors", "terminal", "x"), None),
    ],
)
def test_color_usage_errors(capsys, monkeypatch, arguments, variable):
    monkeypatch.delenv("FASTENOUGH_COLOR_SCHEME", raising=False)
    if variable is not None:
        monkeypatch.setenv("FASTENOUGH_COLOR_SCHEME", variable)
    with pytest.raises(SystemExit) as error:
        browser.main(list(arguments))
    assert error.value.code == 2


@linux
@pytest.mark.slow
def test_dump_asks_the_terminal(pty_factory, scheme_page):
    pty = pty_factory(24, 80)
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "fastenough.browser",
            "--dump",
            "--color-scheme",
            "terminal",
            "--color",
            "none",
            scheme_page,
        ],
        stdin=pty.slave,
        stdout=pty.slave,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ, TERM="xterm"),
    )
    try:
        pty.read_until(b"\x1b[c", timeout=30)
        pty.send(b"\x1b]11;rgb:0/0/0\x07\x1b[?62c")
        pty.read_until(b"It is night", timeout=60)
        deadline = time.monotonic() + 30
        while child.poll() is None:
            pty.read()
            assert time.monotonic() < deadline
        assert child.returncode == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


@pytest.mark.parametrize("colors", ["page", "terminal"])
def test_dump_a_coloured_footer_is_not_the_canvas(capsys, tmp_path, colors):
    path = tmp_path / "footer.html"
    path.write_text(
        "<style>:root{color-scheme: dark} body{margin:0}</style><p>text</p>"
        "<div style='background:#c00000'>footer</div>"
    )
    arguments = ("--dump", "--color", "truecolor", "--colors", colors)
    _, out, _ = browse(capsys, *arguments, str(path))
    assert "48;2;192;0;0" in out
    assert ("48;2;18;18;18" in out) == (colors == "page")


def test_the_terminal_shell_pages_get_the_fonts(monkeypatch):
    from fastenough.ui.shells import terminal

    def options(fonts, no_sandbox):
        made = {}
        if no_sandbox:
            from fastenough import driver

            monkeypatch.setattr(
                driver, "InProcessPages", lambda **kw: made.update(kw) or "here"
            )
        else:
            from fastenough.ui import dump

            monkeypatch.setattr(
                dump, "_sandbox_pages", lambda **kw: (made.update(kw) or "sb", "")
            )
        terminal._pages(no_sandbox, "light", fonts)(None)
        return made

    assert options("system", False)["fonts"] is True
    assert options("bitmap", False)["fonts"] is False
    assert "fonts" in options("system", True)
    assert "fonts" not in options("bitmap", True)
