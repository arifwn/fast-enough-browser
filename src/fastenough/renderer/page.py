"""``Page``: one document prepared for rendering (step 1a).

Planned: ``Page(document, *, viewport_width, url=None, measurer=None, resolver=None)``
holds a ``fastenough.dom`` document (or any object implementing the
``fastenough.css`` document protocol). It collects the document's style
sheets once and keeps one ``css.StyleResolver`` per layout width, built
with a ``css.media.MediaContext`` of that width, since media queries and
viewport units are evaluated when a resolver is built; a caller-supplied
``resolver`` is used for every width. ``layout()`` lays the page out at
``viewport_width`` with the measurer (``fonts.metrics``) and returns the
root box; every box keeps its element, its computed style and its
border-box ``Rect``.

Layouts are per measurer and viewport width: the text backend lays the
page out with a ``CellMeasurer`` at ``columns * 8`` CSS pixels, the raster
backend (step 1b) with a font measurer at the pixel width. ``paint()``
(step 1b) produces a display list; ``element_at()`` (hit testing) is later.
"""
