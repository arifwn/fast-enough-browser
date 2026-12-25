"""Anonymous boxes take only inherited properties from their parent."""

from __future__ import annotations

import base64

import pytest

from fastenough import dom, renderer
from fastenough.renderer.backends.text import TextBackend
from fastenough.renderer.images import encode_png

_PNG = encode_png(4, 4, b"\xff\x00\x00\x80" * 16)
_URL = "data:image/png;base64," + base64.b64encode(_PNG).decode()

_STYLES = [
    f"background-image:url({_URL})",
    "background:rgba(0,0,255,.5)",
    "box-shadow:5px 5px 0 rgba(0,0,0,.5)",
    "border-radius:9px;box-shadow:inset 0 0 0 4px rgba(0,0,0,.5)",
    "outline:3px solid rgba(0,0,0,.5)",
    "clip-path:inset(2px)",
]


def _markup(kind: str, style: str, anonymous: bool) -> str:
    """The same content, with or without a box the engine has to make up."""
    mixed = "text <div>b</div>"
    plain = "<div>text </div><div>b</div>"
    row = "display:table-row"
    cell = "display:table-cell"
    table = "display:table;border-spacing:0;width:100px"
    if kind in ("block", "flex"):
        flex = ";display:flex;flex-direction:column" if kind == "flex" else ""
        body = mixed if anonymous else plain
        return f"<div style='width:100px;{style}{flex}'>{body}</div>"
    if kind == "table":
        body = (
            mixed
            if anonymous
            else f"<div style={row}><div style={cell}>{mixed}</div></div>"
        )
        return f"<div style='{table};{style}'>{body}</div>"
    body = mixed if anonymous else f"<div style={cell}>{mixed}</div>"
    return f"<div style='{table}'><div style='{row};{style}'>{body}</div></div>"


def _page(markup: str) -> renderer.Page:
    html = f"<style>body{{margin:8px;font-size:8px}}</style>{markup}"
    return renderer.Page(dom.parse(html), viewport_width=200, viewport_height=80)


def _painted(page: renderer.Page) -> list[str]:
    return [
        type(command).__name__
        for command in page.display_list(200)
        if type(command).__name__ != "DrawText"
    ]


@pytest.mark.parametrize("kind", ["block", "flex", "table", "row"])
@pytest.mark.parametrize("style", _STYLES)
def test_anonymous_boxes_do_not_repeat_their_parents_paint(kind, style):
    with_anonymous = _painted(_page(_markup(kind, style, True)))
    assert with_anonymous == _painted(_page(_markup(kind, style, False)))


def test_text_mode_draws_the_background_image_once():
    style = f"background-image:url({_URL})"
    grids = [
        TextBackend(columns=30).render(_page(_markup("block", style, anonymous)))
        for anonymous in (True, False)
    ]
    assert grids[0].to_data() == grids[1].to_data()


def test_anonymous_block_does_not_take_the_aspect_ratio():
    page = _page(
        "<div style='width:100px;aspect-ratio:1/1'>text <div>b</div></div>",
    )
    body = page.layout(200).children[0]
    anonymous = body.children[0].children[0]
    assert anonymous.is_anonymous
    assert anonymous.border_box.height < 40
