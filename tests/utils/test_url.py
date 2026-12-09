"""Tests for ``fastenough.utils.url``."""

from __future__ import annotations

import pytest

from fastenough.utils.url import document_base_url, resolve_url


@pytest.mark.parametrize(
    ("base_url", "href", "expected"),
    [
        (None, "/foo/bar", "/foo/bar"),
        (None, "https://example.com/a", "https://example.com/a"),
        (
            "https://example.com/dir/page.html",
            "sub.css",
            "https://example.com/dir/sub.css",
        ),
        (
            "https://example.com/dir/page.html",
            "/root.css",
            "https://example.com/root.css",
        ),
        (
            "https://example.com/dir/page.html",
            "https://other.test/x",
            "https://other.test/x",
        ),
        (
            "https://example.com/dir/page.html",
            "#frag",
            "https://example.com/dir/page.html#frag",
        ),
    ],
)
def test_resolve_url(base_url: str | None, href: str, expected: str) -> None:
    assert resolve_url(base_url, href) == expected


@pytest.mark.parametrize(
    ("url", "base_href", "expected"),
    [
        ("https://example.com/a.html", None, "https://example.com/a.html"),
        (None, None, None),
        ("https://example.com/a.html", "/sub/", "https://example.com/sub/"),
        (
            "https://example.com/a.html",
            "https://cdn.example.com/",
            "https://cdn.example.com/",
        ),
        (
            "https://example.com/a.html",
            "data:text/html,hi",
            "https://example.com/a.html",
        ),
        (
            "https://example.com/a.html",
            "DATA:text/plain,x",
            "https://example.com/a.html",
        ),
        (
            "https://example.com/a.html",
            "javascript:void(0)",
            "https://example.com/a.html",
        ),
        (
            "https://example.com/a.html",
            "JavaScript:alert(1)",
            "https://example.com/a.html",
        ),
        (None, "https://example.com/base/", "https://example.com/base/"),
        (None, "javascript:void(0)", None),
    ],
)
def test_document_base_url(
    url: str | None, base_href: str | None, expected: str | None
) -> None:
    assert document_base_url(url, base_href) == expected
