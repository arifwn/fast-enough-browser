import pytest

from fastenough.utils.data_url import parse_data_url


@pytest.mark.parametrize(
    ("url", "mime_type", "body"),
    [
        ("data:,A%20b", "text/plain;charset=US-ASCII", b"A b"),
        ("data:text/html,<p>#frag", "text/html", b"<p>"),
        ("DATA:TEXT/HTML;Charset=UTF-8,x", "text/html;charset=UTF-8", b"x"),
        ("data:;charset=utf-8,x", "text/plain;charset=utf-8", b"x"),
        ("data:;base64,WA", "text/plain;charset=US-ASCII", b"X"),
        ("data:image/png; BASE64 ,aGk=", "image/png", b"hi"),
        ("data:x/y;base64,aG%6B%3D", "x/y", b"hi"),
        ("data:x/y;base64,a G\nk=", "x/y", b"hi"),
        ("data:base64,WA", "text/plain;charset=US-ASCII", b"WA"),
        ("data:;base64;x=y,WA", "text/plain;x=y", b"WA"),
        ("data:nonsense,z", "text/plain;charset=US-ASCII", b"z"),
        ("data: text/plain ;a=b ;c,z", "text/plain;a=b", b"z"),
        ('data:a/b;q="x;\\"y",z', 'a/b;q="x;\\"y"', b"z"),
        ("data:a/b;n=1;n=2;=3;m=,z", "a/b;n=1", b"z"),
        ("data:,é,%ff%zz", "text/plain;charset=US-ASCII", b"\xc3\xa9,\xff%zz"),
        (" da\tta:,a\nb ", "text/plain;charset=US-ASCII", b"ab"),
    ],
)
def test_parse_data_url(url, mime_type, body):
    data = parse_data_url(url)
    assert (data.mime_type, data.body) == (mime_type, body)


@pytest.mark.parametrize(
    ("url", "declared"),
    [("data:,x", False), ("data:;charset=a,x", False), ("data:a/b,x", True)],
)
def test_declared(url, declared):
    assert parse_data_url(url).declared is declared


@pytest.mark.parametrize(
    "url",
    ["data:text/plain", "data:;base64,a", "data:;base64,ab=c", "data:;base64,*", "x:,"],
)
def test_malformed(url):
    with pytest.raises(ValueError, match=r".+"):
        parse_data_url(url)
