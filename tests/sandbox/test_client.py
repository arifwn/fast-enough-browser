"""The browser's side of the engine process, against good and hostile engines."""

import os
import sys
import time
from pathlib import Path

import pytest

from fastenough.sandbox import CallError, EngineError, EngineProcess, SandboxPages
from fastenough.sandbox._messages import MAX_BLOB
from fastenough.utils.progress import ProgressCancelled

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux only")

HOSTILE = str(Path(__file__).with_name("hostile_engine.py"))


def children():
    path = Path(f"/proc/self/task/{os.getpid()}/children")
    if not path.exists():
        pytest.skip("no /proc children list")
    found = set()
    for task in Path("/proc/self/task").iterdir():
        try:
            found |= set((task / "children").read_text().split())
        except OSError:
            pass
    return found


@pytest.fixture(autouse=True)
def no_child_outlives_its_test():
    before = children()
    yield
    assert children() <= before


def open_page(pages, html=b"<p>x</p>", url="http://h/", loader=None):
    headers = [("Content-Type", "text/html")]
    return pages(url, 200, headers, [html], loader or (lambda url: None))


def hostile(mode, **options):
    options.setdefault("start_timeout", 10.0)
    return SandboxPages(_command=[sys.executable, "-I", HOSTILE, mode], **options)


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("garbage", "invalid message"),
        ("oversized", "invalid message"),
        ("big-blob", "a message of"),
        ("wrong-pixels", "pixels that do not match"),
        ("unasked-move", "not asked for"),
        ("unknown-type", "unknown message type"),
        ("wrong-id", "a call that was not made"),
        ("wrong-method", "a call that was not made"),
        ("fetch-order", "out of order"),
        ("font-index", "not in the index"),
        ("font-path", "invalid message"),
        ("dies", "killed by SIGKILL"),
        pytest.param("nothing", "did not answer in", marks=pytest.mark.slow),
        pytest.param("partial", "did not answer in", marks=pytest.mark.slow),
        pytest.param("chatter", "did not answer in", marks=pytest.mark.slow),
    ],
)
def test_a_hostile_engine_is_ended_and_reported(mode, message):
    pages = hostile(mode, call_timeout=2.0)
    try:
        page = open_page(pages)
        pid = page._engine.pid
        with pytest.raises(EngineError, match=message):
            page.frame_pixels(10, 10)
        assert not Path(f"/proc/{pid}").exists()
        with pytest.raises(EngineError):
            page.info()
    finally:
        pages.close()


def test_an_engine_cannot_show_another_address():
    pages = hostile("other-page")
    try:
        with pytest.raises(EngineError, match="another page"):
            open_page(pages).info()
    finally:
        pages.close()


def test_an_engine_cannot_navigate_from_a_context_menu():
    pages = hostile("context-navigates")
    try:
        with pytest.raises(EngineError, match="navigated"):
            open_page(pages).context_at(1, 1)
    finally:
        pages.close()


def test_an_engine_that_speaks_out_of_turn_is_ended():
    pages = hostile("unasked", call_timeout=5.0)
    try:
        page = open_page(pages)
        with pytest.raises(CallError):
            page.info()
        time.sleep(0.3)
        with pytest.raises(EngineError, match="no call outstanding"):
            page.info()
    finally:
        pages.close()


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("dies-at-start", "exit status 3"),
        ("garbage-at-start", "invalid message"),
        ("early", "before it was ready"),
        pytest.param("silent", "did not start in", marks=pytest.mark.slow),
    ],
)
def test_a_start_that_goes_wrong(mode, message):
    pages = hostile(mode, start_timeout=2.0)
    with pytest.raises(EngineError, match=message):
        pages.report()


def test_an_insufficient_lock_opens_no_page():
    pages = hostile("insufficient")
    try:
        with pytest.raises(EngineError, match="not sufficient"):
            open_page(pages)
    finally:
        pages.close()


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["after-close-ignores-quit", "stubborn"])
def test_close_kills_what_does_not_quit(mode):
    pages = hostile(mode)
    page = open_page(pages)
    start = time.monotonic()
    page.close()
    page.close()
    assert time.monotonic() - start < 10


def test_a_noisy_engine_is_drained_and_logged_within_limits(caplog):
    pages = hostile("stderr-flood")
    try:
        with pytest.raises(CallError):
            open_page(pages).info()
        assert 0 < len(caplog.records) <= 200
    finally:
        pages.close()


def test_an_engine_that_closes_its_stderr():
    pages = hostile("closes-stderr", call_timeout=5.0)
    try:
        page = open_page(pages)
        # The second reads the log's end again, which was once a KeyError.
        for _ in range(2):
            with pytest.raises(CallError):
                page.info()
    finally:
        pages.close()


@pytest.mark.slow
def test_an_engine_that_does_not_stop_is_killed():
    def stop(event):
        # "open" reports nothing; the call that follows reports for ever.
        raise ProgressCancelled

    pages = hostile("chatter", progress=stop, cancel_grace=0.5)
    try:
        page = open_page(pages)
        pid = page._engine.pid
        start = time.monotonic()
        with pytest.raises(ProgressCancelled):
            page.info()
        assert time.monotonic() - start < 5
        assert not Path(f"/proc/{pid}").exists()
    finally:
        pages.close()


@pytest.mark.slow
def test_a_loader_that_stops_leaves_the_page_usable():
    stopping = [True]

    def loader(url):
        if stopping:
            stopping.clear()
            raise ProgressCancelled
        return "p::after { content: ' there' }"

    pages = SandboxPages()
    try:
        page = open_page(pages, b"<link rel=stylesheet href=a.css><p>hi", loader=loader)
        with pytest.raises(ProgressCancelled):
            page.frame_cells(20)
        frame = page.frame_cells(20)
        assert "hi there" in "".join(c[0] for row in frame["rows"] for c in row)
    finally:
        pages.close()


@pytest.mark.slow
def test_an_engine_over_its_memory_limit():
    pages = SandboxPages(memory_limit=400 * 1024 * 1024)
    try:
        page = open_page(pages)
        with pytest.raises(EngineError, match="memory"):
            page.frame_pixels(9000, 9000)
    finally:
        pages.close()


@pytest.mark.slow
def test_stop_during_a_long_load():
    seen = []

    def stop(event):
        seen.append(event)
        raise ProgressCancelled

    pages = SandboxPages(progress=stop)
    try:
        start = time.monotonic()
        with pytest.raises(ProgressCancelled):
            open_page(pages, b"<div><p>word word</p></div>" * 100_000)
        assert seen
        assert time.monotonic() - start < 10
    finally:
        pages.close()


@pytest.mark.slow
def test_stop_during_a_call_leaves_the_page_usable():
    stopping = []

    def stop(event):
        if stopping:
            raise ProgressCancelled

    pages = SandboxPages(progress=stop)
    try:
        page = open_page(pages, b"<div><p>word word</p></div>" * 3000)
        stopping.append(True)
        start = time.monotonic()
        with pytest.raises(ProgressCancelled):
            page.frame_cells(80)
        assert time.monotonic() - start < 10
        stopping.clear()
        assert page.info()["url"] == "http://h/"
        assert page.frame_cells(80, 5)["rows"]
    finally:
        pages.close()


@pytest.mark.slow
def test_the_loader_runs_here_and_its_failures_reach_the_page():
    asked = []

    def loader(url):
        asked.append((url, os.getpid()))
        if url.endswith("bad.css"):
            raise OSError("refused")
        return "p::after { content: ' there' }"

    pages = SandboxPages()
    try:
        page = open_page(
            pages,
            b"<link rel=stylesheet href=a.css><link rel=stylesheet href=bad.css><p>hi",
            loader=loader,
        )
        frame = page.frame_cells(20)
        assert "hi there" in "".join(c[0] for row in frame["rows"] for c in row)
        assert asked == [
            ("http://h/a.css", os.getpid()),
            ("http://h/bad.css", os.getpid()),
        ]
    finally:
        pages.close()


def test_bad_arguments_are_refused_before_they_are_sent():
    pages = SandboxPages()
    try:
        page = open_page(pages)
        with pytest.raises(ValueError, match="finite"):
            page.scroll_to(float("nan"), 0)
        with pytest.raises(TypeError):
            page.scroll_to(1)
        assert page.info()["status"] == 200
    finally:
        pages.close()


def test_the_interface_fits_a_selectors_loop():
    import selectors

    engine = EngineProcess()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(engine, selectors.EVENT_READ)
            events = []
            deadline = time.monotonic() + 30
            while not events and time.monotonic() < deadline:
                selector.select(1.0)
                events = engine.handle()
        assert events[0]["type"] == "ready"
        assert engine.report.sufficient
    finally:
        engine.close()


@pytest.mark.parametrize(
    ("args", "limit"),
    [
        ({"method": "info", "args": {}}, 16),
        ({"method": "frame_cells", "args": {"columns": 80}}, 24),
        ({"method": "frame_pixels", "args": {"width": 1024, "height": 768}}, 19),
    ],
)
def test_the_raw_bytes_allowed_depend_on_the_call(args, limit):
    engine = EngineProcess(command=[sys.executable, "-I", HOSTILE, "silent"])
    try:
        engine._limit_answer({"type": "call", **args})
        assert engine._reader.max_blob // (1024 * 1024) == limit
        full = {"width": 100, "height": 100, "full_page": True}
        engine._limit_answer({"type": "call", "method": "frame_pixels", "args": full})
        assert engine._reader.max_blob == MAX_BLOB
    finally:
        engine.close()


@pytest.mark.slow
def test_a_page_with_a_url_of_megabytes():
    url = "data:text/html," + "a" * (6 * 1024 * 1024)
    pages = SandboxPages()
    try:
        page = open_page(pages, b"<a href=''>here</a>", url=url)
        assert page.info()["url"] == url
        assert page.frame_cells(20)["links"][0][1] == url
    finally:
        pages.close()


def test_the_color_scheme_reaches_the_engine():
    html = (
        b"<style>:root{color-scheme: light dark}</style>"
        b"<picture><source media='(prefers-color-scheme: dark)' srcset=night.png>"
        b"<img src=day.png></picture>"
    )
    pages = SandboxPages(color_scheme="dark")
    try:
        if not pages.report().sufficient:
            pytest.skip("no sufficient lock here")
        page = open_page(pages, html)
        assert [r["url"] for r in page.subresources()] == ["http://h/night.png"]
        frame = page.frame_pixels(40, 200)
        assert frame["rgba"][-4:-1] == b"\x12\x12\x12"
        assert page.set_color_scheme("light")["changed"]
        assert page.frame_pixels(40, 200)["rgba"][-4:-1] == b"\xff\xff\xff"
        # Pages made from now on take the factory's preference.
        pages.color_scheme = "light"
        second = open_page(pages, html)
        assert [r["url"] for r in second.subresources()] == ["http://h/day.png"]
    finally:
        pages.close()


def test_an_engine_prepared_ahead_serves_the_next_page():
    pages = SandboxPages(start_timeout=2.0)
    try:
        pages.prepare()
        spare = pages._spare
        pages.prepare()  # once is enough
        assert pages._spare is spare
        # Idle for longer than a start may take: it has said it is ready.
        time.sleep(3.0)
        page = open_page(pages)
        assert page._engine is spare
        assert page.info()["title"] == ""
    finally:
        pages.close()


def test_a_locked_engine_describes_a_page_to_save():
    def loader(url):
        return b"@import 'b.css'; p { x: url(i.png) }" if url.endswith("a.css") else b""

    long = b"<p>" + b"x" * 100_000
    pages = SandboxPages()
    try:
        page = open_page(
            pages,
            b"<link rel=stylesheet href=a.css><img srcset='p.png 2x'>" + long,
            loader=loader,
        )
        page.frame_cells(20, 3)
        described = page.describe_for_saving()
    finally:
        pages.close()
    document, sheet = described["files"][0], described["files"][1]
    assert len(document["text"]) > 100_000
    assert [r["url"] for r in described["resources"]] == [
        "http://h/a.css",
        "http://h/p.png",
        "http://h/b.css",
    ]
    assert described["resources"][0]["file"] == 1
    assert sheet["text"].startswith('@charset "UTF-8";@import ')
    assert [ref[1] for ref in sheet["refs"]] == [2]
