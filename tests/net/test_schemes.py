import os

import pytest

from fastenough import net
from fastenough.utils.progress import ProgressCancelled


@pytest.fixture
def session():
    return net.Session()


def test_data(session):
    response = session.fetch("data:text/css;charset=utf-8,a%7B%7D")
    assert response.body == b"a{}"
    assert response.content_type == "text/css;charset=utf-8"
    assert response.status == 200
    assert session.fetch(net.Request("data:,x", method="HEAD")).body == b""


def test_malformed_data(session):
    with pytest.raises(net.NetworkError, match="malformed"):
        session.fetch("data:x")


def test_about_blank(session):
    response = session.fetch("about:blank?x#y")
    assert (response.body, response.content_type) == (b"", "text/html;charset=utf-8")
    with pytest.raises(net.NetworkError):
        session.fetch("about:config")


def test_file(session, tmp_path):
    path = tmp_path / "a b é.css"
    path.write_bytes(b"p{}")
    response = session.fetch(path.as_uri() + "?q#f")
    assert (response.body, response.content_type) == (b"p{}", "text/css")
    local = path.as_uri().replace("file://", "file://localhost")
    assert session.fetch(local).body == b"p{}"


def test_file_types_and_symlinks(session, tmp_path):
    (tmp_path / "x.svg.gz").write_bytes(b"1")
    (tmp_path / "noext").write_bytes(b"2")
    (tmp_path / "link.html").symlink_to(tmp_path / "noext")
    assert (
        session.fetch((tmp_path / "x.svg.gz").as_uri()).content_type
        == "application/gzip"
    )
    assert session.fetch((tmp_path / "noext").as_uri()).content_type is None
    linked = session.fetch((tmp_path / "link.html").as_uri())
    assert (linked.body, linked.content_type) == (b"2", "text/html")


@pytest.mark.parametrize(
    "url",
    [
        "file://example.com/etc/passwd",
        "file:relative",
        "file:///tmp/a%2Fb",
        "file:///tmp/a%00b",
        "file:///nonexistent/fastenough",
        "file:///",
        "file:///dev/zero",
    ],
)
def test_file_refusals(session, url):
    with pytest.raises(net.NetworkError):
        session.fetch(url)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
def test_a_pipe_is_refused_without_blocking(session, tmp_path):
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(net.NetworkError, match="regular"):
        session.fetch((tmp_path / "pipe").as_uri())


def test_limits(session, tmp_path):
    (tmp_path / "big").write_bytes(b"x" * 100)
    for url in ((tmp_path / "big").as_uri(), "data:," + "x" * 100):
        with pytest.raises(net.TooLargeError):
            session.fetch(net.Request(url, max_body=99))
        assert net.Session(max_body=100).fetch(url).body == b"x" * 100


def test_unknown_scheme(session):
    with pytest.raises(net.NetworkError, match="no handler") as info:
        session.fetch("gopher://x/")
    assert info.value.url == "gopher://x/"


def test_registered_scheme(session):
    def handler(request, context):
        return net.Response(request.url, body=b"page")

    session.register_scheme("View-Source", handler)
    assert session.fetch("view-source:x").body == b"page"
    with pytest.raises(ValueError, match="scheme"):
        session.register_scheme("a b", handler)


def test_a_failing_handler_is_a_network_error_and_nothing_else_is_tried(session):
    def handler(request, context):
        raise KeyError("broken")

    session.register_scheme("data", handler)
    with pytest.raises(net.NetworkError, match="KeyError"):
        session.fetch("data:,x")


def test_the_limit_holds_for_a_registered_handler(session):
    session.register_scheme(
        "x", lambda request, context: net.Response("x:", body=b"ab")
    )
    with pytest.raises(net.TooLargeError):
        session.fetch(net.Request("x:", max_body=1))


def test_progress_and_cancel_at_every_report(
    session, tmp_path, make_events, every_report
):
    (tmp_path / "f").write_bytes(b"x" * 200_000)
    url = (tmp_path / "f").as_uri()
    events = make_events()
    session.fetch(url, progress=events)
    done = [e.done for e in events.finish() if e.phase == "step"]
    assert done[-1] == 200_000
    for number in range(1, len(events.events) + 1):
        cancelled = make_events(cancel_at=number)
        with pytest.raises(ProgressCancelled):
            session.fetch(url, progress=cancelled)
        assert len(cancelled.events) == number
    assert session.fetch(url).body == b"x" * 200_000


@pytest.mark.parametrize("error", [RuntimeError, OSError, net.NetworkError])
def test_an_exception_of_the_callback_is_not_converted(
    session, tmp_path, make_events, every_report, error
):
    (tmp_path / "f").write_bytes(b"x")
    events = make_events(cancel_at=2, error=error)
    with pytest.raises(error) as info:
        session.fetch((tmp_path / "f").as_uri(), progress=events)
    assert info.value is events.raised


@pytest.mark.parametrize(
    ("document", "url", "allowed"),
    [
        ("https://a/", "data:,x", True),
        ("https://a/", "about:blank", True),
        ("https://a/", "FILE:///etc/passwd", False),
        ("https://a/", " fi\nle:///etc/passwd", False),
        ("data:,x", "file:///etc/passwd", False),
        ("about:blank", "file:///etc/passwd", False),
        (None, "file:///etc/passwd", False),
        ("https://a/", "view-source:x", False),
        ("view-source:x", "view-source:y", True),
        ("file:///x.html", "data:,x", True),
    ],
)
def test_loader_policy(document, url, allowed):
    session = net.Session()
    asked = []

    def handler(request, context):
        asked.append(request.url)
        return net.Response(request.url)

    for scheme in ("file", "view-source"):
        session.register_scheme(scheme, handler)
    load = session.loader(document)
    if allowed:
        load(url)
    else:
        with pytest.raises(net.RefusedError):
            load(url)
        assert not asked


def test_loader_returns_a_resource_and_reports_its_own_fetch(make_events):
    events = make_events()
    load = net.Session().loader("https://a/", progress=events)
    resource = load("data:text/css,p{}")
    assert (resource.data, resource.content_type) == (b"p{}", "text/css")
    assert [s[:2] for s in events.summary()] == [("start", "fetch"), ("end", "fetch")]
    with pytest.raises(net.RefusedError):
        load("file:///etc/passwd")
    assert events.finish()[-1].error is not None


def test_loader_adds_its_bytes_to_the_engine_fetch(make_events, every_report):
    from fastenough import css, dom

    events = make_events()
    load = net.Session().loader("https://a/", progress=make_events(cancel_at=1))
    document = dom.parse('<link rel=stylesheet href="data:text/css,p{}">')
    sheets = css.document_stylesheets(document, loader=load, progress=events)
    assert sheets[0].load_error is None
    fetches = [e for e in events.finish() if e.work == "fetch"]
    assert len({e.id for e in fetches}) == 1
    assert [e.done for e in fetches if e.phase == "step"][-1] == 3
