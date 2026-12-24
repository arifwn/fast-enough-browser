import pytest

from fastenough.utils.encoding import encode
from fastenough.utils.forms import (
    FileEntry,
    encode_multipart,
    encode_text_plain,
    encode_urlencoded,
)


def test_urlencoded_bytes():
    entries = [("a b", "c&d=e"), ("n", "x\ny\rz"), ("u", "é*-._~")]
    assert encode_urlencoded(entries) == (
        "a+b=c%26d%3De&n=x%0D%0Ay%0D%0Az&u=%C3%A9*-._%7E"
    )


def test_urlencoded_legacy_encoding_and_unmappable():
    assert encode_urlencoded([("q", "é€☃")], "windows-1252") == (
        "q=%E9%80%26%239731%3B"
    )
    assert encode_urlencoded([("q", "Ж")], "windows-1251") == "q=%C6"


@pytest.mark.parametrize(
    ("encoding", "expected"),
    [
        ("UTF-16LE", b"\xc3\xa9"),
        ("replacement", b"\xc3\xa9"),
        ("Shift_JIS", b"&#233;"),
    ],
)
def test_encode_output_encoding(encoding, expected):
    assert encode("é", encoding) == expected


def test_encode_lone_surrogate():
    assert encode("\ud800", "UTF-8") == b"?"


def test_text_plain_and_file_names():
    entries = [("a", "b"), ("f", FileEntry("x.txt", "text/plain", b"data"))]
    assert encode_text_plain(entries) == b"a=b\r\nf=x.txt\r\n"


def test_multipart():
    body, content_type = encode_multipart(
        [('na"me', "v\nw"), ("f", FileEntry("", "application/octet-stream", b""))],
        boundary="B",
    )
    assert content_type == "multipart/form-data; boundary=B"
    assert body == (
        b'--B\r\nContent-Disposition: form-data; name="na%22me"\r\n\r\n'
        b"v\r\nw\r\n"
        b'--B\r\nContent-Disposition: form-data; name="f"; filename=""\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n\r\n"
        b"--B--\r\n"
    )
