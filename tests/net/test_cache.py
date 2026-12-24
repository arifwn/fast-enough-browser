"""The HTTP cache: what is stored, reused and asked again (ADR 0039)."""

from email.utils import formatdate

import pytest

from fastenough import net
from fastenough.net import cache as rules

URL = "https://example.com/a"


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def time(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr("fastenough.net.session.time", clock)
    return clock


class Web:
    """Answers with the responses of ``routes``, and counts the requests."""

    def __init__(self, session, clock):
        self.clock = clock
        self.asked = []
        self.routes = {}
        session.register_scheme("https", self)

    def set(self, url, *headers, status=200, body=b"body"):
        self.routes[url] = status, list(headers), body

    def __call__(self, request, context):
        self.asked.append(request)
        url = request.url.partition("#")[0]
        status, headers, body = self.routes.get(url, (200, [], b"body"))
        fields = [("Date", formatdate(self.clock.now, usegmt=True)), *headers]
        if status == 304:
            body = b""
        return net.Response(request.url, status=status, headers=fields, body=body)


@pytest.fixture
def web(clock):
    session = net.Session()
    web = Web(session, clock)
    web.session = session
    web.get = lambda url=URL, **kwargs: session.fetch(net.Request(url, **kwargs))
    return web


def _hits(web, clock, after=0.0, url=URL, **kwargs):
    """Whether a second request, ``after`` seconds later, stayed at home."""
    web.get(url)
    clock.now += after
    before = len(web.asked)
    web.get(url, **kwargs)
    return len(web.asked) == before


@pytest.mark.parametrize(
    ("headers", "after", "hit"),
    [
        ([], 0, False),
        ([("Cache-Control", "max-age=60")], 59, True),
        ([("Cache-Control", "max-age=60")], 61, False),
        ([("Cache-Control", "Max-Age=60, public")], 59, True),
        ([("Cache-Control", "max-age=60"), ("Age", "50")], 11, False),
        ([("Cache-Control", "max-age=1e30")], 0, False),
        ([("Cache-Control", "max-age=" + "9" * 31)], 10**8, True),
        ([("Cache-Control", "max-age=\u00b2")], 0, False),
        ([("Cache-Control", "max-age=60, no-cache")], 0, False),
        ([("Cache-Control", "max-age=60, no-store")], 0, False),
        ([("Cache-Control", "max-age=60"), ("Pragma", "no-cache")], 0, False),
        (
            [("Cache-Control", "max-age=60, immutable"), ("Pragma", "no-cache")],
            0,
            False,
        ),
        ([("Cache-Control", 'community="a,no-store", max-age=60')], 0, True),
        ([("Expires", formatdate(1_800_000_060, usegmt=True))], 59, True),
        ([("Expires", formatdate(1_800_000_060, usegmt=True))], 61, False),
        ([("Expires", "0"), ("Last-Modified", formatdate(0))], 0, False),
        # A tenth of the time since the last change.
        ([("Last-Modified", formatdate(1_800_000_000 - 1000))], 99, True),
        ([("Last-Modified", formatdate(1_800_000_000 - 1000))], 101, False),
        (
            [
                ("Last-Modified", formatdate(1_800_000_000 - 1000)),
                ("Cache-Control", "must-revalidate"),
            ],
            0,
            False,
        ),
        ([("Cache-Control", "max-age=60"), ("Vary", "*")], 0, False),
        ([("Cache-Control", "max-age=60"), ("Vary", "Authorization")], 0, False),
        ([("Cache-Control", "max-age=60"), ("Vary", "Accept-Encoding")], 0, True),
    ],
)
def test_freshness(web, clock, headers, after, hit):
    web.set(URL, *headers)
    assert _hits(web, clock, after) is hit


@pytest.mark.parametrize(
    ("status", "headers", "hit"),
    [
        (301, [], True),
        (404, [("Cache-Control", "max-age=60")], True),
        (302, [], False),
        (302, [("Cache-Control", "max-age=60")], True),
        (500, [("ETag", '"x"')], False),
        (500, [("Cache-Control", "max-age=60")], True),
        (206, [("Cache-Control", "max-age=60")], False),
    ],
)
def test_statuses(web, clock, status, headers, hit):
    web.set(URL, *headers, status=status)
    assert _hits(web, clock) is hit


@pytest.mark.parametrize(
    "arguments",
    [
        {"headers": {"Authorization": "x"}},
        {"headers": {"Cookie": "a=1"}},
        {"headers": {"Range": "bytes=0-1"}},
        {"headers": {"If-None-Match": '"x"'}},
        {"headers": {"Cache-Control": "no-store"}},
        {"cache": "no-store"},
        {"cache": "reload"},
        {"method": "HEAD"},
        {"body": b"query"},
    ],
)
def test_requests_that_bypass(web, clock, arguments):
    web.set(URL, ("Cache-Control", "max-age=60"))
    assert not _hits(web, clock, **arguments)


@pytest.mark.parametrize(
    "arguments",
    [{"headers": {"Authorization": "x"}}, {"cache": "no-store"}],
)
def test_bypassing_requests_store_nothing(web, arguments):
    web.set(URL, ("Cache-Control", "max-age=60"))
    web.get(**arguments)
    assert len(web.session.cache) == 0


def test_revalidation(web, clock):
    modified = formatdate(clock.now - 100, usegmt=True)
    web.set(
        URL,
        ("Cache-Control", "max-age=10"),
        ("ETag", '"v1"'),
        ("Last-Modified", modified),
        ("Content-Type", "text/plain"),
        ("X-Version", "1"),
    )
    first = web.get()
    assert (first.body, first.from_cache) == (b"body", False)
    clock.now += 20
    web.set(
        URL,
        ("Cache-Control", "max-age=100"),
        ("Content-Type", "evil/type"),
        ("Content-Length", "0"),
        ("X-Version", "2"),
        ("X-Content-Type-Options", "nosniff"),
        ("Set-Cookie", "seen=1"),
        status=304,
    )
    second = web.get()
    sent = web.asked[-1].headers
    assert sent["if-none-match"] == '"v1"'
    assert sent["if-modified-since"] == modified
    assert (second.status, second.body, second.from_cache) == (200, b"body", True)
    assert second.headers["x-version"] == "2"
    assert second.headers["content-type"] == "text/plain"
    assert "content-length" not in second.headers
    assert "x-content-type-options" not in second.headers
    # The 304's cookie is taken, and its new lifetime counts.
    assert web.session.cookies.cookies()[0].name == "seen"
    clock.now += 50
    assert web.get().from_cache
    assert len(web.asked) == 2
    # A new answer replaces the entry.
    clock.now += 100
    web.set(URL, ("Cache-Control", "max-age=100"), body=b"new")
    assert web.get().body == b"new"
    assert web.get().body == b"new"
    assert len(web.asked) == 3


def test_a_failed_revalidation_is_an_error(web, clock):
    web.set(URL, ("ETag", '"v1"'))
    web.get()

    def broken(request, context):
        raise net.NetworkError("gone")

    web.session.register_scheme("https", broken)
    with pytest.raises(net.NetworkError, match="gone"):
        web.get()


@pytest.mark.parametrize("immutable", [False, True])
def test_no_cache_mode_and_immutable(web, clock, immutable):
    control = "max-age=100" + (", immutable" if immutable else "")
    web.set(URL, ("Cache-Control", control), ("ETag", '"v"'))
    assert _hits(web, clock, cache="no-cache") is immutable


@pytest.mark.parametrize(
    ("headers", "after", "hit"),
    [
        ({"Cache-Control": "max-age=0"}, 0, False),
        ({"Cache-Control": "max-age=30"}, 20, True),
        ({"Cache-Control": "max-age=30"}, 40, False),
        ({"Cache-Control": "no-cache"}, 0, False),
        ({"Pragma": "no-cache"}, 0, False),
        ({"Pragma": "no-cache", "Cache-Control": "max-age=30"}, 0, True),
    ],
)
def test_the_requests_directives(web, clock, headers, after, hit):
    web.set(URL, ("Cache-Control", "max-age=100, immutable"), ("ETag", '"v"'))
    assert _hits(web, clock, after, headers=headers) is hit


@pytest.mark.parametrize("status", [200, 303])
def test_a_post_whose_body_fails_still_invalidates(web, clock, status):
    web.set(URL, ("Cache-Control", "max-age=60"))
    web.get()

    def half(request, context):
        context.headers_received(status, net.Headers())
        raise net.NetworkError("cut short")

    web.session.register_scheme("https", half)
    with pytest.raises(net.NetworkError):
        web.get(method="POST")
    assert len(web.session.cache) == 0


def test_vary(web, clock):
    web.set(URL, ("Cache-Control", "max-age=60"), ("Vary", "Accept, X-Who"))
    assert _hits(web, clock)
    assert not _hits(web, clock, headers={"X-Who": "me"})
    assert web.get(headers={"X-Who": "me"}).from_cache


def test_vary_on_the_cookies_of_the_jar(web, clock):
    web.set(URL, ("Cache-Control", "max-age=60"), ("Vary", "Cookie"))
    web.get()
    assert web.get().from_cache
    web.session.cookies.add(net.Cookie("a", "1", "example.com"))
    assert not web.get().from_cache
    assert web.get().from_cache


def test_set_cookie_is_not_replayed(web, clock):
    web.set(URL, ("Cache-Control", "max-age=60"), ("Set-Cookie", "a=1"))
    assert "set-cookie" in web.get().headers
    web.session.cookies.clear()
    assert "set-cookie" not in web.get().headers
    assert web.session.cookies.cookies() == []


def test_partitions(web, clock):
    web.set(URL, ("Cache-Control", "max-age=60"))
    one = web.session.loader("https://one.example/")
    two = web.session.loader("https://two.example/")
    for load in (one, one, two, two):
        load(URL)
    assert len(web.asked) == 2
    # A navigation's partition is its own site.
    web.get()
    web.get()
    assert len(web.asked) == 3


def test_fragments_share_an_entry(web, clock):
    web.set(URL, ("Cache-Control", "max-age=60"))
    web.get(URL + "#one")
    response = web.get(URL + "#two")
    assert response.from_cache
    assert response.url == URL + "#two"


@pytest.mark.parametrize(
    ("status", "kept"), [(200, False), (303, False), (404, True), (500, True)]
)
def test_unsafe_methods_invalidate(web, clock, status, kept):
    other = "https://example.com/other"
    for url in (URL, other):
        web.set(url, ("Cache-Control", "max-age=60"))
        web.get(url)
    headers = [("Location", "/other")] if status != 303 else []
    web.set(URL, *headers, status=status)
    web.get(URL, method="POST", redirect="manual")
    assert (("https://example.com", URL) in web.session.cache._entries) is kept
    if status != 303:
        assert (("https://example.com", other) in web.session.cache._entries) is kept


def test_a_cached_redirect(web, clock):
    target = "https://example.com/b"
    web.set(URL, ("Location", "/b"), status=301, body=b"")
    web.set(target, ("Cache-Control", "max-age=60"), body=b"there")
    for _ in range(2):
        response = web.get()
        assert (response.body, response.url_list) == (b"there", (URL, target))
    assert len(web.asked) == 2
    # Its body was never read, so a caller that wants the redirect asks again.
    assert web.get(redirect="manual").status == 301
    assert len(web.asked) == 3


def test_a_hit_obeys_max_body(web, clock):
    web.set(URL, ("Cache-Control", "max-age=60"))
    web.get()
    with pytest.raises(net.TooLargeError):
        web.get(max_body=1)


def test_no_cache_at_all(clock):
    session = net.Session(cache=None)
    web = Web(session, clock)
    web.set(URL, ("Cache-Control", "max-age=60"))
    session.fetch(URL)
    session.fetch(URL)
    assert len(web.asked) == 2


def _entry(body=b""):
    return net.StoredResponse(200, "OK", net.Headers(), body, 0.0, 0.0)


def test_memory_cache_evicts_the_least_recently_used():
    cache = net.MemoryCache(10_000, max_entry_bytes=5_000)
    for name in "abc":
        cache.put(("", name), _entry(bytes(2_000)))
    assert cache.get(("", "a")) is not None
    cache.put(("", "d"), _entry(bytes(2_000)))
    cache.put(("", "e"), _entry(bytes(2_000)))
    assert cache.get(("", "b")) is None
    assert cache.get(("", "a")) is not None
    assert cache.size <= 10_000
    # Too large: not stored, and what it replaces goes.
    cache.put(("", "a"), _entry(bytes(6_000)))
    assert cache.get(("", "a")) is None
    cache.put(("p", "c"), _entry())
    cache.remove_url("c")
    assert cache.get(("", "c")) is None
    assert cache.get(("p", "c")) is None
    cache.clear()
    assert (len(cache), cache.size) == (0, 0)
    assert isinstance(cache, net.CacheStore)


def test_heuristic_and_age_rules():
    headers = net.Headers([("Date", formatdate(1000, usegmt=True)), ("Age", "5")])
    entry = net.StoredResponse(410, "Gone", headers, b"", 1008.0, 1010.0)
    assert rules._lifetime(entry) == float("inf")
    # Apparent age 10, against 5 of Age and 2 of delay.
    assert rules._age(entry, 1110.0) == 110


def test_revalidation_over_the_wire(server):
    server.reply("/", b"hello", headers=[("ETag", '"1"')])
    session = net.Session()
    assert not session.fetch(server.url + "/").from_cache
    server.reply("/", status=304, headers=[("ETag", '"1"')], length=False)
    response = session.fetch(server.url + "/")
    assert (response.body, response.status, response.from_cache) == (
        b"hello",
        200,
        True,
    )
    assert server.requests[-1][2]["If-None-Match"] == '"1"'


def test_a_hit_over_tls_makes_no_request(tls_server, trusting):
    tls_server.reply("/", b"hello", headers=[("Cache-Control", "max-age=60")])
    session = net.Session(ssl_context=trusting)
    for _ in range(3):
        assert session.fetch(tls_server.url + "/").body == b"hello"
    assert len(tls_server.requests) == 1


@pytest.mark.parametrize("body", [b"hello", b""])
def test_a_hit_is_reported(server, make_events, body):
    server.reply("/", body, headers=[("Cache-Control", "max-age=60")])
    session = net.Session()
    for cached in (False, True):
        events = make_events()
        session.fetch(server.url + "/", progress=events)
        end = events.events[-1]
        assert (end.phase, end.work, end.cached) == ("end", "fetch", cached)
    assert len(server.requests) == 1
