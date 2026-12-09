"""Shared fixtures for renderer tests."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from fastenough import dom, renderer


@pytest.fixture
def render_text() -> Callable[..., str]:
    """Return a helper that parses HTML and renders it via ``TextBackend``."""

    def _render(
        html: str,
        columns: int = 80,
        *,
        ascii: bool = False,
        references: bool = False,
        url: str | None = None,
    ) -> str:
        doc = dom.parse(html)
        page = renderer.Page(doc, url=url)
        grid = renderer.TextBackend(columns=columns, ascii=ascii).render(page)
        return grid.to_string(references=references)

    return _render
