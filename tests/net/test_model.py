import pytest

from fastenough import net
from fastenough.net._url import normalize_url, parse_http_url


def test_headers_are_case_insensitive_ordered_and_repeatable():
    headers = net.Headers([("Set-Cookie", "a=1"), ("X", "y"), ("set-cookie", "b=2")])
    assert headers["SET-COOKIE"] == "a=1, b=2"
    assert headers.get_all("set-cookie") == ["a=1", "b=2"]
    assert list(headers) == ["set-cookie", "x"]
    assert len(headers) == 2
    assert headers.multi_items()[2] == ("set-cookie", "b=2")
    assert headers.get("missing") is None
    assert 1 not in headers
    assert net.Headers(headers).multi_items() == headers.multi_items()


def test_request_normalizes_and_copies():
    request = net.Request("http://a/", "post", {"A": "b"}, bytearray(b"x"))
    assert (request.method, request.body, request.headers["a"]) == ("POST", b"x", "b")
    assert net.Request("http://a/", "Patch").method == "Patch"


@pytest.mark.parametrize(
    "arguments",
    [
        {"method": "GE T"},
        {"headers": {"Host": "x"}},
        {"headers": {"Content-Length": "1"}},
        {"headers": {"a b": "x"}},
        {"headers": {"a": "x\r\nb: c"}},
        {"redirect": "maybe"},
        {"max_body": -1},
    ],
)
def test_request_rejects(arguments):
    with pytest.raises(ValueError):  # noqa: PT011
        net.Request("http://a/", **arguments)


@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan")])
def test_timeouts_are_positive_and_finite(value):
    with pytest.raises(ValueError, match="idle"):
        net.Timeouts(idle=value)


def test_response_content_type_and_charset():
    response = net.Response(
        "http://a/",
        headers=[
            ("Content-Type", "text/plain"),
            ("content-type", 'a/b; charset="utf-8"'),
        ],
    )
    assert response.content_type == 'a/b; charset="utf-8"'
    assert response.charset == "utf-8"
    assert response.url_list == ("http://a/",)
    assert response.ok
    assert not response.redirected
    assert not net.Response("x:", status=404).ok
    assert net.Response("x:").charset is None


def test_an_http_error_is_not_an_exception_class_of_timeouts():
    assert issubclass(net.FetchTimeoutError, net.NetworkError)
    assert net.HTTPStatusError("x", status=404).status == 404


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (" HTTP://ExAmple.COM:80 ", "http://example.com/"),
        ("https://a:443/x", "https://a/x"),
        ("https://a:8443/x", "https://a:8443/x"),
        ("http:\\\\a\\b\\c?d\\e", "http://a/b/c?d\\e"),
        ("http://a/b c/é?q=ü x#f g", "http://a/b%20c/%C3%A9?q=%C3%BC%20x#f%20g"),
        ("http://a/%41%zz", "http://a/%41%zz"),
        ("http://a/b/../c/./d/%2E%2e", "http://a/c/"),
        ("http://a/..", "http://a/"),
        ("http://a?", "http://a/?"),
        ("ht\ntp://a/\tb", "http://a/b"),
        ("http://bücher.example/", "http://xn--bcher-kva.example/"),
        ("http://[0:0:0:0:0:0:0:1]:81/", "http://[::1]:81/"),
        ("DATA:text/plain,A ", "data:text/plain,A"),
    ],
)
def test_normalize_url(url, expected):
    assert normalize_url(url) == expected
    assert normalize_url(expected) == expected


@pytest.mark.parametrize(
    "url",
    [
        "a/b",
        "http://",
        "http://a b/",
        "http://a:99999/",
        "http://a:1x/",
        "http://[::1",
        "http://[zz]/",
        "http://a%00b/",
        "http://" + "é" * 300 + "/",
    ],
)
def test_invalid_urls(url):
    with pytest.raises(net.NetworkError):
        parse_http_url(url)


def test_credentials_are_refused():
    with pytest.raises(net.RefusedError):
        parse_http_url("http://user:secret@a/")


def test_target_and_host_header():
    url = parse_http_url("http://[::1]:8000/a?b#c")
    assert (url.host, url.host_header, url.target) == ("::1", "[::1]:8000", "/a?b")
