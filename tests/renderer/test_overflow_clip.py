"""Tests for ``overflow`` clipping in raster and text backends (step 2a)."""

from __future__ import annotations

from fastenough import dom, renderer
from fastenough.renderer.images import encode_png


def _pixel(buf: renderer.RasterBackend, x: int, y: int) -> tuple[int, int, int, int]:
    idx = (y * buf.width + x) * 4
    return (buf.rgba[idx], buf.rgba[idx + 1], buf.rgba[idx + 2], buf.rgba[idx + 3])


def test_raster_overflow_clip_padding_box_and_per_axis() -> None:
    html = """
    <style>body { margin: 0; }</style>
    <div style="width:40px;height:20px;padding:4px;border:4px solid #000000;overflow:hidden;background:#ffffff">
      <div style="width:100px;height:60px;background:#ff0000"></div>
    </div>
    <div style="width:30px;height:20px;margin-top:20px;overflow-x:clip;overflow-y:visible">
      <div style="width:80px;height:40px;background:#00ff00"></div>
    </div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc)
    buf = renderer.RasterBackend(120, 120)
    page.paint(buf)

    # Box 1: border [0..56) x [0..36), padding [4..52) x [4..32), content [8..48) x [8..28).
    # Child starts at (8, 8) and overflows right & bottom, clipped to padding box [4..52) x [4..32).
    assert _pixel(buf, 2, 10) == (0, 0, 0, 255)  # border intact
    assert _pixel(buf, 10, 10) == (255, 0, 0, 255)  # inside content
    assert _pixel(buf, 50, 30) == (255, 0, 0, 255)  # inside padding box
    assert _pixel(buf, 54, 10) == (0, 0, 0, 255)  # right border not overwritten
    assert _pixel(buf, 60, 10) == (255, 255, 255, 255)  # outside clipped
    assert _pixel(buf, 10, 34) == (0, 0, 0, 255)  # bottom border not overwritten
    assert _pixel(buf, 10, 40) == (255, 255, 255, 255)  # below clipped

    # Box 2 starts at y=56: overflow-x: clip, overflow-y: visible.
    assert _pixel(buf, 20, 65) == (0, 255, 0, 255)
    assert _pixel(buf, 40, 65) == (255, 255, 255, 255)  # x clipped at 30
    assert _pixel(buf, 20, 85) == (0, 255, 0, 255)  # y NOT clipped!


def test_raster_nested_clips_and_inline_block_clip() -> None:
    html = """
    <style>body { margin: 0; }</style>
    <div style="width:40px;height:40px;overflow:hidden">
      <div style="width:60px;height:20px;overflow:hidden">
        <div style="width:80px;height:80px;background:#0000ff"></div>
      </div>
    </div>
    <span style="display:inline-block;width:20px;height:20px;overflow:hidden">
      <div style="width:50px;height:50px;background:#ff00ff"></div>
    </span>
    """
    doc = dom.parse(html)
    buf = renderer.RasterBackend(100, 80)
    renderer.Page(doc).paint(buf)

    # Nested clip intersection: min(40, 60) x min(40, 20) = 40x20
    assert _pixel(buf, 35, 15) == (0, 0, 255, 255)
    assert _pixel(buf, 45, 15) == (255, 255, 255, 255)
    assert _pixel(buf, 15, 25) == (255, 255, 255, 255)

    # Inline-block at y=40, 20x20
    assert _pixel(buf, 10, 50) == (255, 0, 255, 255)
    assert _pixel(buf, 25, 50) == (255, 255, 255, 255)
    assert _pixel(buf, 10, 65) == (255, 255, 255, 255)


def test_text_backend_overflow_clipping_text_bg_and_image() -> None:
    png = encode_png(32, 32, b"\xff\x00\x00\xff" * (32 * 32))
    html = """<!DOCTYPE html>
    <style>body { margin: 0; }</style>
    <div style="width:32px;height:16px;overflow:hidden;background:#00ff00">abcdefgh</div>
    <div style="width:16px;height:16px;overflow:hidden"><img src="https://x/a.png"></div>
    """
    doc = dom.parse(html)
    page = renderer.Page(doc, loader=lambda _u: png)
    grid = renderer.TextBackend(columns=10).render(page)

    assert grid.width == 10
    assert len(grid.rows) == 2
    assert grid.to_string().splitlines()[0] == "abcd"
    # Background only covers 4 columns (32px / 8px)
    assert grid.rows[0][3].bg == (0, 255, 0)
    assert grid.rows[0][4].bg is None

    # Image (32x32 -> 4x2 cells) clipped to 16x16 (2x1 cells)
    assert len(grid.images) == 1
    pl = grid.images[0]
    assert (pl.row, pl.column, pl.rows, pl.columns) == (1, 0, 1, 2)
    assert pl.source.width == 16.0
    assert pl.source.height == 16.0


def test_body_overflow_propagates_to_viewport_100vh_60_paragraphs() -> None:
    paragraphs = "".join(f"<p>Paragraph {i}</p>" for i in range(60))
    html = f"<style>body{{height:100vh;overflow-x:hidden}}</style>{paragraphs}"
    page = renderer.Page(dom.parse(html))
    dl = page.display_list()
    assert not any(isinstance(cmd, renderer.display_list.PushClip) for cmd in dl)
    text = renderer.TextBackend(columns=40).render(page).to_string()
    assert "Paragraph 59" in text


def test_body_overflow_hidden_propagates_and_does_not_clip_page() -> None:
    html = (
        "<style>html,body{margin:0} body{overflow:hidden;height:300px}</style>"
        '<div style="height:350px;background:#ffffff"></div>'
        '<div style="height:40px;background:#ff0000">bottom</div>'
    )
    page = renderer.Page(dom.parse(html))
    dl = page.display_list()
    assert not any(isinstance(cmd, renderer.display_list.PushClip) for cmd in dl)
    text = renderer.TextBackend(columns=40).render(page).to_string()
    assert "bottom" in text
    buf = renderer.RasterBackend(40, 400)
    buf.draw(dl)
    assert _pixel(buf, 10, 360) == (255, 0, 0, 255)


def test_html_overflow_scroll_propagates_and_does_not_clip_root() -> None:
    html = (
        "<style>html{overflow-y:scroll;height:60px} html,body{margin:0}</style>"
        '<div style="height:80px;background:#ffffff"></div>'
        '<div style="height:40px;background:#00ff00">below</div>'
    )
    page = renderer.Page(dom.parse(html))
    dl = page.display_list()
    assert not any(isinstance(cmd, renderer.display_list.PushClip) for cmd in dl)
    text = renderer.TextBackend(columns=40).render(page).to_string()
    assert "below" in text
    buf = renderer.RasterBackend(40, 150)
    buf.draw(dl)
    assert _pixel(buf, 10, 90) == (0, 255, 0, 255)


def test_body_keeps_clipping_when_html_has_non_visible_overflow() -> None:
    html = (
        "<style>html{overflow-y:scroll} html,body{margin:0} "
        "body{overflow:hidden;height:300px}</style>"
        '<div style="height:320px;background:#ffffff"></div>'
        '<div style="height:40px;background:#ff0000">clipped</div>'
    )
    page = renderer.Page(dom.parse(html))
    dl = page.display_list()
    assert any(isinstance(cmd, renderer.display_list.PushClip) for cmd in dl)
    text = renderer.TextBackend(columns=40).render(page).to_string()
    assert "clipped" not in text
    buf = renderer.RasterBackend(40, 400)
    buf.draw(dl)
    assert _pixel(buf, 10, 330) == (255, 255, 255, 255)


def test_propagated_body_overflow_does_not_establish_bfc_for_margin_collapse() -> None:
    # Body propagates overflow:hidden to viewport, so it is not a BFC root and
    # its first child's top margin collapses through body.
    doc_prop = dom.parse(
        "<style>html,body{margin:0} body{overflow:hidden} p{margin:40px 0 0 0}</style>"
        "<p>hi</p>"
    )
    root_prop = renderer.Page(doc_prop).layout()
    body_prop = root_prop.children[0]
    assert body_prop.border_box.y == 40.0

    # When html also has non-visible overflow, body keeps overflow:hidden and is a BFC.
    doc_bfc = dom.parse(
        "<style>html{overflow-y:scroll} html,body{margin:0} body{overflow:hidden} "
        "p{margin:40px 0 0 0}</style><p>hi</p>"
    )
    root_bfc = renderer.Page(doc_bfc).layout()
    body_bfc = root_bfc.children[0]
    assert body_bfc.border_box.y == 0.0
