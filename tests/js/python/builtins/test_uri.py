from __future__ import annotations

import pytest

from fastenough import js


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("encodeURI", "a b;/?:@&=+$,#'é", "a%20b;/?:@&=+$,#'%C3%A9"),
        ("encodeURIComponent", "a b;/?#-_.!~*'()", "a%20b%3B%2F%3F%23-_.!~*'()"),
        ("encodeURIComponent", "\U0001f600\x00", "%F0%9F%98%80%00"),
        ("encodeURIComponent", "", ""),
        ("decodeURI", "%3B%2F%23%41%20", "%3B%2F%23A "),
        ("decodeURIComponent", "%3b%2F%23%41", ";/#A"),
        ("decodeURIComponent", "%F0%9F%98%80é", "\U0001f600é"),
        ("decodeURIComponent", "\ud800%41", "\ud800A"),
        ("escape", "a b+é€\U0001f600", "a%20b+%E9%u20AC%uD83D%uDE00"),
        ("unescape", "%u20ac%e9%20%zz%u12%", "€é %zz%u12%"),
        ("unescape", "%uD83D%uDE00", "\U0001f600"),
    ],
)
def test_uri(s, name, text, expected):
    assert s(name).call(None, text) == expected


@pytest.mark.parametrize(
    "text", [chr(0xD800), chr(0xDC00), "a\ud800b", "\ud800x\ud800"]
)
@pytest.mark.parametrize("name", ["encodeURI", "encodeURIComponent"])
def test_lone_surrogates(s, name, text):
    with pytest.raises(js.ThrownError, match="URIError"):
        s(name).call(None, text)


@pytest.mark.parametrize(
    "text",
    [
        "%",
        "%4",
        "%zz",
        "%80",
        "%C3",
        "%C3A9",
        "%C3%41",
        "%C0%AF",
        "%ED%A0%80",
        "%F4%90%80%80",
        "%F8%80%80%80%80",
        "%+1",
    ],
)
@pytest.mark.parametrize("name", ["decodeURI", "decodeURIComponent"])
def test_bad_escapes(s, name, text):
    with pytest.raises(js.ThrownError, match="URIError"):
        s(name).call(None, text)


def test_long_strings_cross_chunks(s):
    text = "a é%" * 5000
    encoded = s("encodeURIComponent").call(None, text)
    assert s("decodeURIComponent").call(None, encoded) == text
    assert s("unescape").call(None, s("escape").call(None, text)) == text


@pytest.mark.parametrize(
    "name",
    [
        "encodeURI",
        "encodeURIComponent",
        "decodeURI",
        "decodeURIComponent",
        "escape",
        "unescape",
    ],
)
def test_a_long_string_can_be_stopped(make, name):
    s = make(steps=2000)
    function = s(name)
    with pytest.raises(js.Terminated):
        function.call(None, "a" * 2_000_000)
