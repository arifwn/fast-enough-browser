"""A page over ``net``: the loader, and ``tools/render.py`` with a URL."""

import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from fastenough import dom, net, renderer
from fastenough.utils.progress import ProgressCancelled

TOOL = Path(__file__).parents[2] / "tools" / "render.py"


def _png():
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    rows = b"\0" + b"\xff\0\0" * 2
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows * 2))
        + chunk(b"IEND", b"")
    )


def _site(server, tmp_path):
    secret = tmp_path / "secret.css"
    secret.write_text("body::after { content: 'LEAKED' }", encoding="utf-8")
    page = (
        f'<link rel=stylesheet href="{secret.as_uri()}">'
        '<link rel=stylesheet href="style.css">'
        '<img src="pixel.png" alt="pixel"><img src="missing.png" alt="gone">'
        "<p>caf\u0430</p>"
    ).encode("koi8-r")
    server.reply("/", status=302, headers=[("Location", "/dir/page")])
    server.reply(
        "/dir/page", page, headers=[("Content-Type", "text/html; charset=koi8-r")]
    )
    server.reply(
        "/dir/style.css",
        b"p::before { content: 'styled ' }",
        headers=[("Content-Type", "text/css")],
    )
    server.reply("/dir/pixel.png", _png(), headers=[("Content-Type", "image/png")])


def test_page_with_a_loader(server, tmp_path, make_events, every_report):
    _site(server, tmp_path)
    session = net.Session()
    response = session.fetch(server.url + "/")
    events = make_events()
    page = renderer.Page(
        dom.parse_bytes(response.body, transport_encoding=response.charset),
        url=response.url,
        loader=session.loader(response.url),
        progress=events,
    )
    text = renderer.TextBackend().render(page).to_string()
    assert "styled caf\u0430" in text
    assert "LEAKED" not in text
    [(url, error)] = page.image_errors.items()
    assert url == server.url + "/dir/missing.png"
    assert isinstance(error, net.HTTPStatusError)
    fetches = {e.resource: e for e in events.finish() if e.work == "fetch" and e.done}
    assert fetches[server.url + "/dir/pixel.png"].done == len(_png())
    refused = [
        e
        for e in events.events
        if e.phase == "end" and isinstance(e.error, net.RefusedError)
    ]
    assert len(refused) == 1


def _run(*args, cwd):
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        cwd=cwd,
        timeout=60,
        check=False,
        encoding="utf-8",
    )


def test_render_tool_with_a_url(server, tmp_path):
    _site(server, tmp_path)
    shown = _run(server.url + "/", "--text", "--progress", cwd=tmp_path)
    assert shown.returncode == 0, shown.stderr
    assert "styled caf\u0430" in shown.stdout
    assert "LEAKED" not in shown.stdout
    lines = shown.stderr.splitlines()
    assert f"fetch {server.url}/" in lines
    assert f"received {len(_png())} bytes of {server.url}/dir/pixel.png" in lines
    assert sum(line == f"fetch {server.url}/dir/style.css" for line in lines) == 1
    assert any("RefusedError" in line for line in lines)


def test_render_tool_errors(server, tmp_path):
    shown = _run("http://localhost:25/", "--text", cwd=tmp_path)
    assert shown.returncode == 1
    assert shown.stderr.startswith("error: RefusedError")
    server.reply("/", b"oops", status=500, headers=[("Content-Type", "text/plain")])
    shown = _run(server.url + "/", "--text", cwd=tmp_path)
    assert shown.returncode == 0
    assert "HTTP status 500" in shown.stderr
    assert "parsed as HTML" in shown.stderr
    assert "oops" in shown.stdout


@pytest.mark.parametrize("error", [ProgressCancelled, RuntimeError])
def test_cancel_at_every_report_of_a_page(
    server, tmp_path, make_events, every_report, error
):
    _site(server, tmp_path)
    session = net.Session()
    response = session.fetch(server.url + "/")
    document = dom.parse_bytes(response.body, transport_encoding=response.charset)

    def render(progress):
        page = renderer.Page(
            document,
            url=response.url,
            loader=session.loader(response.url),
            progress=progress,
        )
        return renderer.TextBackend().render(page).to_string()

    expected = render(None)
    number = 1
    while True:
        events = make_events(cancel_at=number, error=error)
        try:
            assert render(events) == expected
        except error as raised:
            assert raised is events.raised  # noqa: PT017
            number += 1
        else:
            # A swallowed exception would end up here too.
            assert events.raised is None
            break
        assert number < 2000
    assert number > 20


@pytest.mark.parametrize("stdin", [False, True])
def test_render_tool_loads_web_subresources_of_a_local_page(server, tmp_path, stdin):
    server.reply(
        "/s.css",
        b"p::before { content: 'fetched ' }",
        headers=[("Content-Type", "text/css")],
    )
    local = tmp_path / "local.css"
    local.write_text("p::after { content: ' local' }", encoding="utf-8")
    html = (
        f'<link rel=stylesheet href="{server.url}/s.css">'
        f'<link rel=stylesheet href="{local.as_uri()}">'
        f'<link rel=stylesheet href="{server.url}/missing.css">'
        f'<img src="{server.url}/missing.png" alt="gone">'
        "<p>text</p>"
    )
    page = tmp_path / "page.html"
    page.write_text(html, encoding="utf-8")
    shown = subprocess.run(
        [sys.executable, str(TOOL), "-" if stdin else str(page), "--text"],
        input=html if stdin else None,
        capture_output=True,
        cwd=tmp_path,
        timeout=60,
        check=False,
        encoding="utf-8",
    )
    assert shown.returncode == 0, shown.stderr
    assert "fetched text local" in shown.stdout
    errors = shown.stderr.splitlines()
    for name in ("missing.css", "missing.png"):
        [line] = [line for line in errors if name in line]
        assert "HTTP status 404" in line


def test_a_cached_subresource_of_a_page_is_reported(server, make_events):
    server.reply(
        "/s.css",
        b"p::before { content: 'styled ' }",
        headers=[("Content-Type", "text/css"), ("Cache-Control", "max-age=60")],
    )
    session = net.Session()
    document = dom.parse("<link rel=stylesheet href=s.css><p>text")
    for cached in (False, True):
        events = make_events()
        page = renderer.Page(
            document,
            url=server.url + "/",
            loader=session.loader(server.url + "/"),
            progress=events,
        )
        assert "styled text" in renderer.TextBackend().render(page).to_string()
        [end] = [e for e in events.events if e.work == "fetch" and e.phase == "end"]
        assert end.cached is cached
    assert len(server.requests) == 1
