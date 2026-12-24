"""Cookies: the jar by itself, and the session that carries them (ADR 0039)."""

import pytest

from fastenough import net
from fastenough.net._dates import parse_date
from fastenough.net._psl import public_suffix, registrable_domain, site_of

URL = "https://www.example.com/dir/page"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def _jar(*headers, url=URL, context=None, clock=None, **kwargs):
    jar = net.CookieJar(clock=clock or Clock())
    jar.set_cookies(url, list(headers), context or net.CookieContext(), **kwargs)
    return jar


def _sent(jar, url=URL, context=None):
    return jar.cookie_header(url, context or net.CookieContext())


@pytest.mark.parametrize(
    ("host", "suffix", "registrable"),
    [
        ("www.example.com", "com", "example.com"),
        ("a.b.example.co.uk", "co.uk", "example.co.uk"),
        ("co.uk", "co.uk", None),
        ("localhost", "localhost", None),
        ("a.b.unknown-tld", "unknown-tld", "b.unknown-tld"),
        ("x.foo.ck", "foo.ck", "x.foo.ck"),
        ("www.ck", "ck", "www.ck"),
        ("a.www.ck", "ck", "www.ck"),
        ("me.github.io", "github.io", "me.github.io"),
        ("www.example.xn--p1ai", "xn--p1ai", "example.xn--p1ai"),
        ("example.com.", "com.", "example.com."),
    ],
)
def test_public_suffixes(host, suffix, registrable):
    assert public_suffix(host) == suffix
    assert registrable_domain(host) == registrable


def test_sites():
    assert site_of("https://a.b.example.com:8443/x") == "https://example.com"
    assert site_of("http://127.0.0.1:1/") == "http://127.0.0.1"
    assert site_of("http://[::1]/") == "http://::1"
    assert site_of("file:///etc/passwd") is None
    assert site_of(None) is None


@pytest.mark.parametrize(
    "text",
    [
        "Thu, 01 Jan 2037 10:00:00 GMT",
        "Thursday, 01-Jan-37 10:00:00 GMT",
        "Thu Jan  1 10:00:00 2037",
        "01 january 2037 10:00:00",
        "2037 10:00:00junk 1stuff Jan",
        "Thu,01-Jan-2037,10:00:00,GMT",
    ],
)
def test_dates(text):
    assert parse_date(text) == parse_date("1 Jan 2037 10:00:00")
    assert parse_date(text) == 2_114_416_800


@pytest.mark.parametrize(
    "text",
    [
        "",
        "0",
        "soon",
        "Thu, 32 Jan 2037 10:00:00",
        "Thu, 01 Jan 1600 10:00:00",
        "Thu, 01 Jan 2037 24:00:00",
        "Thu, 30 Feb 2037 10:00:00",
        "Thu, 01 Jan 2037",
        "Thu, 01 Jan 20370 10:00:00",
    ],
)
def test_bad_dates(text):
    assert parse_date(text) is None


def test_date_value():
    assert parse_date("Thu, 01 Jan 1970 00:01:00 GMT") == 60
    assert parse_date("1-Jan-70 0:1:0") == 60


@pytest.mark.parametrize(
    ("header", "sent"),
    [
        ("a=1", "a=1"),
        ("  a  =  1  ; Path=/", "a=1"),
        ('a="q"', 'a="q"'),
        ("a=b=c", "a=b=c"),
        ("lone", "lone"),
        ("=lone", "lone"),
        ("a=", "a="),
        ("a=\tx\t", "a=x"),
        ("a=caf\xe9; Unknown=thing; Priority=High; flag", "a=caf\xe9"),
        ("", None),
        ("=", None),
        ("; Path=/", None),
        ("a=1\x00", None),
        ("a=1; Path=/\x7f", None),
        ("a=" + "x" * 4095, "a=" + "x" * 4095),
        ("a=" + "x" * 4096, None),
        ("a=1; Domain=" + "x" * 1025, "a=1"),
    ],
)
def test_parsing(header, sent):
    assert _sent(_jar(header)) == sent


def test_expiry():
    clock = Clock()
    jar = _jar(
        "max=1; Max-Age=10",
        "both=1; Max-Age=100; Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        "expires=1; Expires=Thu, 01 Jan 2099 00:00:00 GMT",
        "past=1; Expires=Thu, 01 Jan 1970 00:00:00 GMT",
        "zero=1; Max-Age=0",
        "negative=1; Max-Age=-5",
        "bad=1; Max-Age=1e30",
        "plus=1; Max-Age=+5",
        "huge=1; Max-Age=" + "9" * 31,
        "session=1; Expires=never",
        clock=clock,
    )
    by_name = {cookie.name: cookie for cookie in jar.cookies()}
    assert set(by_name) == {"max", "both", "expires", "bad", "plus", "huge", "session"}
    assert by_name["max"].expires == clock.now + 10
    assert by_name["both"].expires == clock.now + 100
    cap = clock.now + 400 * 86_400
    assert by_name["expires"].expires == by_name["huge"].expires == cap
    assert by_name["bad"].expires is by_name["session"].expires is None
    clock.now += 50
    assert "max=1" not in _sent(jar)
    assert len(jar) == 6


def test_expires_is_corrected_by_the_server_date():
    clock = Clock()
    jar = _jar(
        "a=1; Expires=Thu, 01 Jan 2099 00:00:00 GMT",
        clock=clock,
        server_time=parse_date("Thu, 01 Jan 2099 00:00:00 GMT") - 60,
    )
    assert jar.cookies()[0].expires == clock.now + 60


def test_an_expired_cookie_removes_the_one_it_replaces():
    jar = _jar("a=1; Path=/", "b=2")
    jar.set_cookies(URL, ["a=; Path=/; Max-Age=0"], net.CookieContext())
    assert _sent(jar) == "b=2"


@pytest.mark.parametrize(
    ("header", "url", "stored"),
    [
        ("a=1; Domain=example.com", URL, "example.com"),
        ("a=1; Domain=.Example.COM", URL, "example.com"),
        ("a=1; Domain=www.example.com", URL, "www.example.com"),
        ("a=1; Domain=", URL, "www.example.com"),
        ("a=1; Domain=com", URL, None),
        ("a=1; Domain=other.com", URL, None),
        ("a=1; Domain=ample.com", URL, None),
        ("a=1; Domain=deep.www.example.com", URL, None),
        ("a=1; Domain=ex\xe4mple.com", URL, None),
        ("a=1; Domain=co.uk", "https://a.co.uk/", None),
        ("a=1; Domain=github.io", "https://me.github.io/", None),
        ("a=1; Domain=github.io", "https://github.io/", "github.io"),
        ("a=1; Domain=localhost", "http://localhost/", "localhost"),
        ("a=1; Domain=127.0.0.1", "http://127.0.0.1/", "127.0.0.1"),
        ("a=1; Domain=0.0.1", "http://127.0.0.1/", None),
    ],
)
def test_domains(header, url, stored):
    jar = _jar(header, url=url)
    assert [cookie.domain for cookie in jar.cookies()] == ([stored] if stored else [])


def test_host_only_and_domain_cookies():
    jar = _jar("host=1; Path=/", "domain=1; Path=/; Domain=example.com")
    assert _sent(jar, "https://www.example.com/") == "host=1; domain=1"
    assert _sent(jar, "https://sub.www.example.com/") == "domain=1"
    assert _sent(jar, "https://example.com/") == "domain=1"
    assert _sent(jar, "https://badexample.com/") is None


@pytest.mark.parametrize(
    ("path", "url_path", "matches"),
    [
        ("/", "/", True),
        ("/a", "/a", True),
        ("/a", "/a/b", True),
        ("/a/", "/a/b", True),
        ("/a", "/ab", False),
        ("/a/", "/a", False),
    ],
)
def test_path_matching(path, url_path, matches):
    jar = _jar(f"a=1; Path={path}")
    assert (_sent(jar, f"https://www.example.com{url_path}") == "a=1") is matches


def test_default_path():
    jar = _jar("a=1", url="https://example.com/one/two/three")
    assert jar.cookies()[0].path == "/one/two"
    jar = _jar("a=1; Path=relative", url="https://example.com/one")
    assert jar.cookies()[0].path == "/"


def test_header_order_and_replacement():
    clock = Clock()
    jar = _jar("first=1; Path=/", clock=clock)
    clock.now += 1
    jar.set_cookies(URL, ["second=2; Path=/", "deep=3; Path=/dir"], net.CookieContext())
    assert _sent(jar) == "deep=3; first=1; second=2"
    clock.now += 1
    # The same value keeps the creation time, another one does not (Chrome).
    jar.set_cookies(URL, ["first=1; Path=/"], net.CookieContext())
    assert _sent(jar) == "deep=3; first=1; second=2"
    jar.set_cookies(URL, ["first=new; Path=/"], net.CookieContext())
    assert _sent(jar) == "deep=3; second=2; first=new"


def test_secure():
    jar = _jar("a=1; Secure", "b=2")
    assert _sent(jar) == "a=1; b=2"
    assert _sent(jar, "http://www.example.com/dir/x") == "b=2"
    insecure = "http://www.example.com/dir/page"
    assert _jar("a=1; Secure", url=insecure).cookies() == []
    # Chrome trusts localhost; we do not.
    assert _jar("a=1; Secure", url="http://localhost/").cookies() == []
    # An insecure origin may not hide a Secure cookie.
    jar.set_cookies(insecure, ["a=evil", "a=evil; Path=/dir/x"], net.CookieContext())
    assert _sent(jar) == "a=1; b=2"
    jar.set_cookies(insecure, ["a=other; Path=/elsewhere"], net.CookieContext())
    assert len(jar) == 3


@pytest.mark.parametrize(
    ("header", "stored"),
    [
        ("__Secure-a=1; Secure", True),
        ("__secure-a=1", False),
        ("__Host-a=1; Secure; Path=/", True),
        ("__HOST-a=1; Secure", False),
        ("__Host-a=1; Secure; Path=/; Domain=example.com", False),
        ("__Host-a=1; Secure; Path=/dir", False),
        ("__Http-a=1; Secure; HttpOnly", True),
        ("__Http-a=1; Secure", False),
        ("__Host-Http-a=1; Secure; HttpOnly; Path=/", True),
        ("__Host-Http-a=1; Secure; HttpOnly", False),
        ("__Secure-x; Secure", False),
        ("=__Host-x=1; Secure; Path=/", False),
    ],
)
def test_prefixes(header, stored):
    assert bool(_jar(header).cookies()) is stored


def test_http_only_and_document_cookie():
    jar = _jar("a=1; HttpOnly", "b=2", "c=3; SameSite=Strict")
    assert _sent(jar) == "a=1; b=2; c=3"
    assert jar.document_cookie(URL) == "b=2; c=3"


@pytest.mark.parametrize(
    ("context", "sent"),
    [
        (net.CookieContext(), "strict=1; lax=1; default=1; none=1"),
        # A link from another site.
        (net.CookieContext(same_site=False), "lax=1; default=1; none=1"),
        # An image on a page of another site.
        (net.CookieContext(same_site=False, navigation=False), "none=1"),
    ],
)
def test_same_site_on_sending(context, sent):
    jar = _jar(
        "strict=1; SameSite=Strict",
        "lax=1; SameSite=lax",
        "default=1",
        "none=1; SameSite=None; Secure",
    )
    assert _sent(jar, context=context) == sent


def test_lax_and_post():
    clock = Clock()
    jar = _jar("lax=1; SameSite=Lax", "default=1; SameSite=bogus", clock=clock)
    post = net.CookieContext(same_site=False, safe_method=False)
    assert _sent(jar, context=post) == "default=1"
    clock.now += 121
    assert _sent(jar, context=post) is None


def test_same_site_on_setting():
    cross = net.CookieContext(same_site=False, navigation=False)
    jar = _jar(
        "strict=1; SameSite=Strict",
        "default=1",
        "none=1; SameSite=None; Secure",
        "insecure=1; SameSite=None",
        context=cross,
    )
    assert [cookie.name for cookie in jar.cookies()] == ["none"]
    navigation = net.CookieContext(same_site=False)
    assert len(_jar("a=1; SameSite=Strict", context=navigation)) == 1


def test_blocked_and_partitioned():
    blocked = net.CookieContext(
        top_level_site="https://top.example",
        same_site=False,
        navigation=False,
        block_unpartitioned=True,
    )
    jar = _jar(
        "plain=1; SameSite=None; Secure",
        "part=1; SameSite=None; Secure; Partitioned",
        "nosecure=1; Partitioned",
        context=blocked,
    )
    assert [(c.name, c.partition_key) for c in jar.cookies()] == [
        ("part", "https://top.example")
    ]
    assert _sent(jar, context=blocked) == "part=1"
    elsewhere = net.CookieContext(top_level_site="https://other.example")
    assert _sent(jar, context=elsewhere) is None


def test_document_cookie_sees_the_partition_of_its_own_page():
    context = net.CookieContext(top_level_site="https://example.com")
    jar = _jar("p=1; Secure; Partitioned", context=context)
    assert jar.document_cookie(URL) == "p=1"
    assert jar.document_cookie("https://other.com/") == ""


def test_limit_of_a_site():
    jar = net.CookieJar()
    context = net.CookieContext()
    jar.set_cookies(URL, ["secure=1; Secure"], context)
    jar.set_cookies(URL, [f"c{number}=1" for number in range(179)], context)
    assert len(jar) == 180
    jar.set_cookies(URL, ["last=1"], context)
    assert len(jar) == 150
    names = {cookie.name for cookie in jar.cookies()}
    # The oldest without Secure went.
    assert {"secure", "last", "c178"} <= names
    assert "c0" not in names


def test_limit_in_all():
    jar = net.CookieJar()
    context = net.CookieContext()
    for number in range(3_301):
        jar.set_cookies(f"https://h{number}.com/", ["a=1"], context)
    assert len(jar) == 3_000
    assert jar.cookies("h0.com") == []
    assert jar.cookies("h3300.com")


def test_add_remove_and_clear():
    clock = Clock()
    jar = net.CookieJar(clock=clock)
    jar.add(net.Cookie("a", "1", "example.com", host_only=False))
    jar.add(net.Cookie("b", "2", "www.example.com", expires=clock.now + 5))
    jar.add(net.Cookie("c", "3", "other.org"))
    assert _sent(jar) == "a=1; b=2"
    assert [c.name for c in jar.cookies("example.com")] == ["a", "b"]
    assert jar.remove(jar.cookies("other.org")[0])
    assert not jar.remove(net.Cookie("c", "3", "other.org"))
    jar.add(net.Cookie("a", "", "example.com", host_only=False, expires=1.0))
    assert _sent(jar) == "b=2"
    jar.clear("example.com")
    assert len(jar) == 0
    jar.add(net.Cookie("c", "3", "other.org"))
    jar.clear()
    assert jar.cookies() == []


@pytest.mark.parametrize(
    "cookie",
    [
        net.Cookie("", "", "a.com"),
        net.Cookie("a=", "1", "a.com"),
        net.Cookie("a", "1;b=2", "a.com"),
        net.Cookie("a", "1\r\nX: y", "a.com"),
        net.Cookie("a", "\u20ac", "a.com"),
        net.Cookie("a", "1", ".a.com"),
        net.Cookie("a", "1", "A.com"),
        net.Cookie("a", "1", "co.uk", host_only=False),
        net.Cookie("a", "1", "a.com", path="x"),
        net.Cookie("a", "1", "a.com", same_site="Lax"),
    ],
)
def test_add_rejects(cookie):
    with pytest.raises(ValueError):  # noqa: PT011
        net.CookieJar().add(cookie)


# A session, with a handler that stands for the whole web.


class Web:
    """Answers any ``http:`` or ``https:`` URL, and keeps what was asked."""

    def __init__(self, session):
        self.routes = {}
        self.asked = []
        session.register_scheme("http", self)
        session.register_scheme("https", self)

    def __call__(self, request, context):
        self.asked.append((request.method, request.url, request.headers.get("cookie")))
        status, headers = self.routes.get(request.url, (200, []))
        return net.Response(request.url, status=status, headers=headers)

    def cookie(self):
        return self.asked[-1][2]


def test_cookies_of_a_redirect():
    session = net.Session()
    web = Web(session)
    web.routes["https://a.example/start"] = (
        302,
        [("Set-Cookie", "a=1"), ("Location", "https://b.example/")],
    )
    web.routes["https://b.example/"] = (
        302,
        [("Set-Cookie", "b=2"), ("Location", "https://a.example/end")],
    )
    web.routes["https://a.example/end"] = (500, [("Set-Cookie", "c=3")])
    assert session.fetch("https://a.example/start").status == 500
    # Each hop has the cookies of its own host, and the error's cookie is kept.
    assert [cookie for _, _, cookie in web.asked] == [None, None, "a=1"]
    session.fetch("https://a.example/x")
    assert web.cookie() == "a=1; c=3"


def test_the_context_of_a_request():
    session = net.Session()
    web = Web(session)
    site = "https://shop.example"
    web.routes[f"{site}/login"] = (
        200,
        [
            ("Set-Cookie", "strict=1; SameSite=Strict; Path=/"),
            ("Set-Cookie", "lax=1; Path=/; SameSite=Lax"),
            ("Set-Cookie", "none=1; SameSite=None; Secure; Path=/"),
        ],
    )
    session.fetch(f"{site}/login")
    session.fetch(f"{site}/")
    assert web.cookie() == "strict=1; lax=1; none=1"
    other = "https://evil.example/page"
    session.fetch(net.Request(f"{site}/", document_url=other))
    assert web.cookie() == "lax=1; none=1"
    session.fetch(net.Request(f"{site}/", "POST", document_url=other))
    assert web.cookie() == "none=1"
    session.fetch(net.Request(f"{site}/", document_url="data:text/html,x"))
    assert web.cookie() == "lax=1; none=1"
    session.loader("https://www.shop.example/")(f"{site}/a.png")
    assert web.cookie() == "strict=1; lax=1; none=1"
    # Another site's page, another scheme and no site: third parties, blocked.
    for document in (other, "http://shop.example/", "file:///tmp/x.html", None):
        session.loader(document)(f"{site}/a.png")
        assert web.cookie() is None


def test_third_party_cookies_can_be_allowed():
    for allowed, expected in ((False, None), (True, "t=1")):
        session = net.Session(third_party_cookies=allowed)
        web = Web(session)
        web.routes["https://cdn.example/a"] = (
            200,
            [("Set-Cookie", "t=1; SameSite=None; Secure")],
        )
        load = session.loader("https://page.example/")
        load("https://cdn.example/a")
        load("https://cdn.example/a")
        assert web.cookie() == expected


def test_no_jar_and_a_callers_cookie():
    session = net.Session(cookies=None)
    web = Web(session)
    web.routes["https://a.example/"] = (200, [("Set-Cookie", "a=1")])
    session.fetch("https://a.example/")
    session.fetch("https://a.example/")
    assert web.cookie() is None
    session = net.Session()
    web = Web(session)
    web.routes["https://a.example/"] = (200, [("Set-Cookie", "a=1")])
    session.fetch("https://a.example/")
    session.fetch(net.Request("https://a.example/", headers={"Cookie": "mine=1"}))
    assert web.cookie() == "mine=1"


def test_a_replaced_jar_and_its_failure():
    class Jar:
        def cookie_header(self, url, context):
            return "replaced=1"

        def set_cookies(self, url, headers, context, *, server_time=None):
            raise KeyError("broken")

    assert isinstance(Jar(), net.CookieStore)
    session = net.Session(cookies=Jar())
    web = Web(session)
    session.fetch("https://a.example/")
    assert web.cookie() == "replaced=1"
    web.routes["https://a.example/"] = (200, [("Set-Cookie", "a=1")])
    with pytest.raises(net.NetworkError, match="broken"):
        session.fetch("https://a.example/")


def test_cookies_over_the_wire(server):
    server.reply(
        "/set",
        status=303,
        headers=[
            ("Set-Cookie", "a=1; Path=/"),
            ("Set-Cookie", "b=2; Path=/; HttpOnly"),
            ("Location", "/read"),
        ],
    )
    server.reply("/read", b"ok")
    session = net.Session()
    session.fetch(server.url + "/set")
    session.fetch(server.url + "/read")
    sent = [headers.get_all("Cookie") for _, _, headers, _ in server.requests]
    assert sent == [None, ["a=1; b=2"], ["a=1; b=2"]]


def test_cookies_are_kept_when_the_body_fails(server):
    head = b"HTTP/1.1 200 OK\r\nSet-Cookie: kept=1\r\nContent-Length: 10\r\n\r\n"
    server.raw("/", head + b"short")
    session = net.Session()
    with pytest.raises(net.NetworkError):
        session.fetch(server.url + "/")
    assert [cookie.name for cookie in session.cookies.cookies()] == ["kept"]
