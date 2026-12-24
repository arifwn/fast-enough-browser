"""Pre-lock engine warming for sandboxed renderer processes."""

from __future__ import annotations

__all__ = ["prepare_engine"]


def prepare_engine() -> None:
    """Warm the engine and load bundled fonts before calling :func:`lock`.

    Imports ``dom`` and ``renderer`` lazily so that importing
    :mod:`fastenough.sandbox` in the browser process loads no engine code.
    """
    from fastenough import dom, renderer
    from fastenough.renderer.fonts.bitmap import _BUNDLED_SIZES, load_spleen_font

    doc = dom.parse("<p>warm</p><svg width='1' height='1'></svg>")
    page = renderer.Page(doc, viewport_width=64, viewport_height=64)
    page.paint(renderer.RasterBackend(64, 64))
    for height in _BUNDLED_SIZES:
        load_spleen_font(height)
