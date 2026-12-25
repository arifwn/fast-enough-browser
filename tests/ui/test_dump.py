"""``fastenough --dump`` and ``fastenough --screenshot``."""

import io
import sys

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
    ],
)
def test_usage_errors(capsys, argv):
    with pytest.raises(SystemExit) as exc:
        browser.main(argv)
    assert exc.value.code == 2
