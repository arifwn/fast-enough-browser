"""Layout, painting and output backends (``fastenough.renderer``).

Turns a parsed document and its computed styles into output: a grid of
styled character cells for text-mode browsing (lynx style), an RGBA pixel
buffer, a PNG file, or drawing calls on a ``Surface`` supplied by a ``ui``
shell. Standard library only (ADR 0002); imports only ``fastenough.css``,
``fastenough.dom`` and ``fastenough.utils`` (ADR 0003). The design is in
``docs/modules/renderer.md`` and ADRs 0006, 0012, 0016 and 0017.

Planned public API (step 1a, pinned)::

    page = renderer.Page(document, viewport_width=1024, url=None, measurer=None, resolver=None)
    root = page.layout()
    grid = renderer.TextBackend(columns=80, ascii=False).render(page)
    grid.to_string(references=False)
    grid.to_ansi(depth="truecolor")

Nothing is implemented yet: the submodules hold docstrings that say what
each one is for and which roadmap step fills it.
"""

from __future__ import annotations

__all__: list[str] = []
