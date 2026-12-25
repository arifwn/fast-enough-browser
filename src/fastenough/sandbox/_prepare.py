"""Pre-lock engine warming for sandboxed renderer processes."""

from __future__ import annotations

__all__ = ["prepare_engine"]

# Modules that the engine imports only when a page needs them. A locked process
# cannot read them any more.
_LAZY_MODULES = (
    "fastenough.css._calc",
    "fastenough.css._svg_path",
    "fastenough.css._svg_transform",
    "fastenough.css.properties",
    "fastenough.css.serialize",
    "fastenough.driver.page",
    "fastenough.renderer.backends._animation",
    "fastenough.renderer.backends.raster",
    "fastenough.renderer.backends.text",
    "fastenough.renderer.fonts.matched",
    "fastenough.renderer.fonts.matching",
    "fastenough.renderer.fonts.source",
    "fastenough.renderer.fonts.web",
    "fastenough.renderer.layout.control",
    "fastenough.renderer.layout.grid",
    "fastenough.renderer.layout.replaced",
    "fastenough.renderer.layout.table",
    "fastenough.renderer.svg._document",
    "fastenough.renderer.svg._text",
)

# One page that walks most of the engine: a table, a grid, a flex box, controls,
# gradients, shadows, a transform, inline and image SVG, and a picture.
_WARM = (
    "<!DOCTYPE html><title>warm</title><style>.g{display:grid}.f{display:flex}"
    "p{background:linear-gradient(red,blue);box-shadow:1px 1px 2px red;"
    "transform:rotate(1deg);border-radius:3px;opacity:.5}li::before{content:'a'}"
    "</style><p>warm <a href=x>link</a> &#x4E00; &#x0600;</p><div class=g><i>1</i>"
    "</div><div class=f><i>2</i></div><table><tr><td>c</table><ol><li>i</ol>"
    "<fieldset><legend>l</legend><input value=v><select><option>o</select>"
    "<input type=checkbox><textarea>t</textarea></fieldset>"
    "<svg width='8' height='8'><defs><linearGradient id=g><stop offset=0 />"
    "</linearGradient></defs><rect width=8 height=8 fill='url(#g)'/>"
    "<text x=0 y=8>s</text></svg>"
    "<img src=\"data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' "
    "width='4' height='4'><rect width='4' height='4'/></svg>\">"
)


def _warm_codecs() -> None:
    """Import every codec; the CJK ones are extension modules."""
    import encodings
    import importlib
    import pkgutil

    for module in pkgutil.iter_modules(encodings.__path__):
        try:
            importlib.import_module(f"encodings.{module.name}")
        except ImportError:
            # ``mbcs`` and ``oem`` exist only on Windows.
            pass


def prepare_engine() -> None:
    """Warm the engine and load bundled fonts before calling :func:`lock`.

    Imports ``dom``, ``renderer`` and ``driver.page`` lazily so that importing
    :mod:`fastenough.sandbox` in the browser process loads no engine code.
    """
    import base64
    import importlib

    from fastenough import dom, renderer
    from fastenough.driver.page import PageSession
    from fastenough.renderer.fonts.bitmap import _BUNDLED_SIZES, load_spleen_font

    _warm_codecs()
    for name in _LAZY_MODULES:
        importlib.import_module(name)

    doc = dom.parse("<p>warm</p><svg width='1' height='1'></svg>")
    page = renderer.Page(doc, viewport_width=64, viewport_height=64)
    page.paint(renderer.RasterBackend(64, 64))

    png = renderer.encode_png(1, 1, bytes(4))
    session = PageSession(
        "about:warm",
        headers=[("Content-Type", "text/html; charset=utf-8")],
        body=_WARM.encode()
        + b"<img src=data:image/png;base64,"
        + base64.b64encode(png)
        + b">",
        width=64,
        height=64,
    )
    session.frame_pixels(64, 64)
    session.frame_cells(20, 10, graphics=True)
    session.find("warm")
    session.focus_next()
    # A document without a doctype loads the quirks sheet.
    PageSession(
        "about:warm", body=b"<p>q", headers=[("Content-Type", "text/html")]
    ).frame_cells(10)
    for kind, body in (("text/plain", b"x"), ("image/png", png)):
        PageSession(
            "about:warm", body=body, headers=[("Content-Type", kind)]
        ).frame_cells(10)

    for height in _BUNDLED_SIZES:
        load_spleen_font(height)
