"""Servers that attack the cookie jar and the HTTP cache (ADR 0039).

Each ends with an error or a bounded store, never with unbounded memory.
"""

import pytest

from fastenough import net

URL = "https://www.example.co.uk/"


class Web:
    def __init__(self, session, headers, body=b""):
        self.headers = headers
        self.body = body
        self.asked = 0
        session.register_scheme("https", self)

    def __call__(self, request, context):
        self.asked += 1
        headers = self.headers(request) if callable(self.headers) else self.headers
        return net.Response(request.url, headers=headers, body=self.body)


@pytest.mark.parametrize(
    "header",
    [
        "".join(f"Set-Cookie: c{number}=1\r\n" for number in range(10_000)),
        "Set-Cookie: big=" + "x" * 1_000_000 + "\r\n",
    ],
    ids=["10000-headers", "1MB-cookie"],
)
def test_over_the_wire_the_headers_are_refused(server, header):
    server.raw("/", f"HTTP/1.1 200 OK\r\n{header}\r\n".encode())
    session = net.Session()
    with pytest.raises(net.TooLargeError):
        session.fetch(server.url + "/")
    assert len(session.cookies) == 0


def test_ten_thousand_cookies_of_one_site():
    # What a replaced handler, or a long browsing session, could hand the jar.
    session = net.Session()
    Web(session, [("Set-Cookie", f"c{number}=1") for number in range(10_000)])
    session.fetch(URL)
    assert 150 <= len(session.cookies) <= 180
    assert session.cookies.cookie_header(URL, net.CookieContext())


@pytest.mark.slow
def test_cookies_of_many_sites_stay_within_the_limit():
    jar = net.CookieJar()
    value = "x" * 4000
    for number in range(50_000):
        jar.set_cookies(f"https://h{number}.com/", [f"a={value}"], net.CookieContext())
        assert len(jar) <= 3_300


def test_a_megabyte_cookie_is_ignored():
    session = net.Session()
    Web(session, [("Set-Cookie", "a=" + "x" * 1_000_000), ("Set-Cookie", "b=1")])
    session.fetch(URL)
    assert [cookie.name for cookie in session.cookies.cookies()] == ["b"]


def test_cookies_for_others():
    session = net.Session()
    domains = ["com", "uk", "co.uk", ".co.uk", "other.co.uk", "example.com"]
    Web(session, [("Set-Cookie", f"a=1; Domain={domain}") for domain in domains])
    session.fetch(URL)
    assert len(session.cookies) == 0


def test_odd_attributes_in_bulk():
    jar = net.CookieJar()
    jar.set_cookies(
        URL,
        [
            "a=1" + ";" * 65_000,
            "b=1; Expires=" + "1 " * 30_000,
            "c=1; Max-Age=1e30",
            "d=1; Max-Age=" + "1" * 1024,
        ],
        net.CookieContext(),
    )
    assert len(jar) == 4


@pytest.mark.parametrize("age", ["1e30", "1" + "0" * 30])
def test_a_huge_max_age(age):
    session = net.Session()
    web = Web(session, [("Cache-Control", f"max-age={age}"), ("Age", "9" * 5000)])
    session.fetch(URL)
    session.fetch(URL)
    assert web.asked == 2
    assert len(session.cache) == 0


def test_quotes_that_never_close():
    session = net.Session()
    control = 'max-age=60, x="' + '\\",a="' * 10_000
    Web(session, [("Cache-Control", control)])
    session.fetch(URL)
    assert session.fetch(URL).from_cache


def test_an_entry_larger_than_the_budget():
    session = net.Session(cache=net.MemoryCache(1_000_000))
    web = Web(session, [("Cache-Control", "max-age=60")], bytes(2_000_000))
    session.fetch(URL)
    assert not session.fetch(URL).from_cache
    assert (web.asked, session.cache.size) == (2, 0)


@pytest.mark.slow
def test_a_hundred_thousand_urls():
    cache = net.MemoryCache(4_000_000)
    session = net.Session(cache=cache)
    Web(session, [("Cache-Control", "max-age=60")], b"x" * 100)
    for number in range(100_000):
        session.fetch(f"{URL}{number}")
    assert cache.size <= 4_000_000
    assert 0 < len(cache) < 4_000_000 / 600
    assert session.fetch(f"{URL}99999").from_cache


@pytest.mark.parametrize(
    "vary",
    [
        [("Vary", ",".join(f"x{number}" for number in range(1_000)))],
        [("Vary", f"x{number}") for number in range(1_000)],
    ],
    ids=["one-field", "many-fields"],
)
def test_vary_on_a_thousand_headers(vary):
    session = net.Session()
    web = Web(session, [("Cache-Control", "max-age=60"), *vary])
    session.fetch(URL)
    session.fetch(URL)
    assert web.asked == 2
    assert len(session.cache) == 0


def test_revalidations_that_grow_the_headers():
    cache = net.MemoryCache(1_000_000)
    session = net.Session(cache=cache)
    count = [0]

    def answer(request, context):
        count[0] += 1
        headers = [("ETag", '"e"'), (f"X-{count[0]}", "y" * 60_000)]
        status = 304 if "if-none-match" in request.headers else 200
        return net.Response(request.url, status=status, headers=headers)

    session.register_scheme("https", answer)
    for _ in range(20):
        assert session.fetch(URL).status == 200
        assert cache.size <= cache.max_entry_bytes


def test_a_redirect_loop_that_sets_cookies():
    session = net.Session()

    def loop(request, context):
        number = int(request.url.rpartition("/")[2])
        headers = [("Set-Cookie", f"c{number}=1"), ("Location", f"/{number + 1}")]
        return net.Response(request.url, status=302, headers=headers)

    session.register_scheme("https", loop)
    with pytest.raises(net.TooManyRedirectsError):
        session.fetch(URL + "0")
    assert len(session.cookies) == 21
