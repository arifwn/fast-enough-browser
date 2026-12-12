"""Tests for ``utils.resource``: loader results with a MIME type."""

from __future__ import annotations

import pytest

from fastenough import css, renderer
from fastenough.utils.resource import Resource, mime_charset, mime_essence


@pytest.mark.parametrize(
    ("content_type", "essence"),
    [
        (None, None),
        ("", None),
        ("  ;charset=utf-8", None),
        ("image/png", "image/png"),
        (" Image/PNG ; q=1", "image/png"),
        ("\ttext/CSS\r\n", "text/css"),
    ],
)
def test_mime_essence(content_type: str | None, essence: str | None) -> None:
    assert mime_essence(content_type) == essence


@pytest.mark.parametrize(
    ("content_type", "charset"),
    [
        (None, None),
        ("text/css", None),
        ("text/css;", None),
        ("text/css; charset=utf-8", "utf-8"),
        ("text/css;CHARSET=Shift_JIS ; x=1", "Shift_JIS"),
        ('text/css; charset="utf-8"', "utf-8"),
        ('text/css; charset="a;\\"b" junk; charset=c', 'a;"b'),
        ('text/css; x="; charset=no"; charset=yes', "yes"),
        ('text/css; charset="unterminated', "unterminated"),
        ("text/css; charset=first; charset=second", "first"),
        ("text/css; charset=; charset=second", "second"),
        ('text/css; charset=""', None),
        ("text/css; charset", None),
        ("text/css; charset=", None),
    ],
)
def test_mime_charset(content_type: str | None, charset: str | None) -> None:
    assert mime_charset(content_type) == charset


def test_resource_copies_buffers_and_rejects_other_types() -> None:
    assert Resource(bytearray(b"ab")).data == b"ab"
    assert type(Resource(memoryview(b"ab")).data) is bytes
    assert Resource("text").content_type is None
    with pytest.raises(TypeError, match="Resource data"):
        Resource(None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="content_type"):
        Resource(b"", b"text/css")  # type: ignore[arg-type]


def test_resource_is_exported_where_loaders_are_used() -> None:
    assert css.Resource is Resource
    assert renderer.Resource is Resource
