"""``Page``: one document prepared for rendering (step 1a).

Planned: ``Page(document, *, viewport_width, url=None, measurer=None, resolver=None)``
holds a ``fastenough.dom`` document (or any object implementing the
``fastenough.css`` document protocol) and a ``css.StyleResolver``, built
from ``css.document_stylesheets(document)`` and a ``css.media.MediaContext`` for
the viewport when none is given. ``layout()`` builds the box tree and lays
it out with the measurer (``fonts.metrics``), returning the root box; every
box keeps its element, its computed style and its border-box ``Rect``.

Layouts are per measurer and viewport width: the text backend lays the
page out with a ``CellMeasurer`` at ``columns * 8`` CSS pixels, the raster
backend (step 1b) with a font measurer at the pixel width. ``paint()``
(step 1b) produces a display list; ``element_at()`` (hit testing) is later.
"""
