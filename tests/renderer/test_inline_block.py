"""Tests for ``inline-block`` layout, baselines, painting, and text mode (step 2a)."""

from __future__ import annotations

import base64
import random

import pytest

from fastenough import dom, renderer
from fastenough.renderer.fonts.bitmap import BitmapFontMeasurer
from fastenough.renderer.fonts.metrics import CellMeasurer
from fastenough.renderer.geometry import Rect
from fastenough.renderer.images import encode_png


def _find_by_id(root: renderer.BlockBox, target_id: str) -> renderer.Box:
    stack: list[renderer.Box] = [root]
    while stack:
        box = stack.pop()
        if (
            box.element is not None
            and hasattr(box.element, "get_attribute")
            and box.element.get_attribute("id") == target_id
        ):
            return box
        if isinstance(box, renderer.BlockBox):
            for line in box.lines:
                for frag in line.fragments:
                    if (
                        isinstance(frag.box, renderer.BlockBox)
                        and frag.box.is_inline_block
                    ):
                        stack.append(frag.box)
        stack.extend(box.children)
    raise AssertionError(f"Element #{target_id} not found")


def test_inline_block_shrink_to_fit_and_auto_margins() -> None:
    html = """
    <style>
      body { margin: 0; }
      .ib {
        display: inline-block;
        margin-left: auto;
        margin-right: auto;
        padding: 0 8px;
        border: 8px solid black;
      }
    </style>
    <div id="c" style="width:160px"><span id="a" class="ib">hi</span> <span id="b" class="ib">hello world</span></div>
    """
    doc = dom.parse(html)
    root = renderer.Page(doc).layout(width=640.0, measurer=CellMeasurer())
    a = _find_by_id(root, "a")
    b = _find_by_id(root, "b")
    assert a.margin.left == 0.0
    assert a.margin.right == 0.0
    # "hi" = 16px + 16px padding + 16px border = 48px; vertical 8px borders snap to 16px each
    assert a.border_box == Rect(0.0, 0.0, 48.0, 48.0)
    # "hello world" = 88px + 32px chrome = 120px; 48 + 120 > 160 -> wraps to line 2
    assert b.border_box == Rect(0.0, 48.0, 120.0, 48.0)


def test_inline_block_explicit_and_percentage_widths() -> None:
    html = """
    <style>body { margin: 0; }</style>
    <div style="width:200px">
      <div id="p" style="display:inline-block;width:50%">x</div>
      <div id="e" style="display:inline-block;width:64px">x</div>
    </div>
    """
    doc = dom.parse(html)
    m = BitmapFontMeasurer()
    root = renderer.Page(doc, measurer=m).layout(width=640.0, measurer=m)
    p = _find_by_id(root, "p")
    e = _find_by_id(root, "e")
    assert p.border_box.width == 100.0
    assert e.border_box.width == 64.0
    assert e.border_box.x > p.border_box.x


def test_inline_block_baselines_cell_and_bitmap() -> None:
    html = """
    <style>body { margin: 0; }</style>
    <div id="line">
      A
      <div id="multi" style="display:inline-block;width:32px">one two</div>
      <div id="empty" style="display:inline-block;width:16px;height:32px;margin-bottom:16px"></div>
      <div id="clip" style="display:inline-block;width:32px;height:32px;overflow:hidden">hi</div>
    </div>
    """
    doc = dom.parse(html)
    for m in (CellMeasurer(), BitmapFontMeasurer()):
        root = renderer.Page(doc, measurer=m).layout(width=640.0, measurer=m)
        line_box = _find_by_id(root, "line")
        assert isinstance(line_box, renderer.BlockBox)
        lb = line_box.lines[0]
        multi = _find_by_id(root, "multi")
        empty = _find_by_id(root, "empty")
        clip = _find_by_id(root, "clip")
        assert isinstance(multi, renderer.BlockBox)
        # multi's last line baseline (in page coordinates) aligns with lb.baseline
        assert multi.lines[-1].baseline == pytest.approx(lb.baseline)
        # empty and overflow:hidden use their bottom margin edge
        assert empty.border_box.bottom + empty.margin.bottom == pytest.approx(
            lb.baseline
        )
        assert clip.border_box.bottom + clip.margin.bottom == pytest.approx(lb.baseline)


@pytest.mark.parametrize("display", ["inline-flex", "inline-grid", "inline-table"])
def test_inline_other_containers_lay_out_as_inline_block(display: str) -> None:
    doc = dom.parse(
        f"<style>body{{margin:0}}</style>"
        f"<span id='a' style='display:{display}'>hi</span>"
        f"<span id='b' style='display:{display}'>there</span>"
    )
    root = renderer.Page(doc).layout(width=640.0, measurer=CellMeasurer())
    a = _find_by_id(root, "a")
    b = _find_by_id(root, "b")
    assert a.border_box == Rect(0.0, 0.0, 16.0, 16.0)
    assert b.border_box == Rect(16.0, 0.0, 40.0, 16.0)


def test_inline_block_text_mode_golden_and_controls() -> None:
    doc = dom.parse(
        "<style>body{margin:0}</style>"
        "<div>A <span style='display:inline-block;background:#ff0000;padding:0 8px'>B</span> C</div>"
        "<div><button>OK</button> <input value='Go'></div>"
    )
    page = renderer.Page(doc)
    grid = renderer.TextBackend(columns=40).render(page)
    lines = grid.to_string().splitlines()
    assert lines[0] == "A  B  C"
    # Padding cells inside the inline-block carry its background color.
    assert grid.rows[0][2].bg == (255, 0, 0)
    assert grid.rows[0][3].bg == (255, 0, 0)
    assert grid.rows[0][4].bg == (255, 0, 0)
    assert "OK" in lines[1]

    dl = page.display_list(width=320.0)
    dump = dl.dump()
    assert "FillRect" in dump
    assert "'B'" in dump
    assert "'OK'" in dump
    assert dump.index("'A '") < dump.index("'B'") < dump.index("' C'")


def test_soft_wrap_opportunities_around_atomic_inlines() -> None:
    b64 = base64.b64encode(encode_png(16, 16, b"\xff\x00\x00\xff" * 256)).decode(
        "ascii"
    )
    # 1. inline-block wraps before and after
    doc = dom.parse(
        "<style>body{margin:0}</style>"
        'aaaa<span style="display:inline-block">bbbb</span>cccc'
    )
    lines = (
        renderer.TextBackend(columns=6)
        .render(renderer.Page(doc))
        .to_string()
        .splitlines()
    )
    assert lines == ["aaaa", "bbbb", "cccc"]

    # 2. NBSP adjacent to atomic inline still wraps (CSS Text 3 §5.1)
    doc_nbsp = dom.parse(
        "<style>body{margin:0}</style>"
        f'aaaa\u00a0<img src="data:image/png;base64,{b64}">\u00a0cccc'
    )
    page_nbsp = renderer.Page(doc_nbsp)
    root_nbsp = page_nbsp.layout(width=48.0, measurer=CellMeasurer())
    body_nbsp = root_nbsp.children[0]
    assert len(body_nbsp.lines) == 3

    # 3. white-space: nowrap / pre forbid wrapping around atomics even if atomic is normal
    for ws in ("nowrap", "pre"):
        doc_no = dom.parse(
            f"<style>body{{margin:0}}</style>"
            f'<div style="white-space:{ws}">aaaa'
            '<span style="display:inline-block;white-space:normal">bbbb</span>cccc</div>'
        )
        root_no = renderer.Page(doc_no).layout(width=48.0, measurer=CellMeasurer())
        div_no = root_no.children[0].children[0]
        assert len(div_no.lines) == 1

    # 4. inline-block with white-space: nowrap inside normal parent still wraps around it
    doc_wrap = dom.parse(
        "<style>body{margin:0}</style>"
        '<div>aaaa<span style="display:inline-block;white-space:nowrap">bbbb</span>cccc</div>'
    )
    lines_wrap = (
        renderer.TextBackend(columns=6)
        .render(renderer.Page(doc_wrap))
        .to_string()
        .splitlines()
    )
    assert lines_wrap == ["aaaa", "bbbb", "cccc"]


def test_min_content_matches_zero_width_layout_property() -> None:
    rng = random.Random(20260401)
    b64 = base64.b64encode(encode_png(16, 16, b"\x00\x00\xff\xff" * 256)).decode(
        "ascii"
    )
    img_tag = f'<img src="data:image/png;base64,{b64}">'
    tokens = [
        "alpha",
        "beta",
        "gamma",
        "日本語",
        "漢字",
        "soft\u00adhyphen",
        " ",
        "<span>in</span>",
        "<span>w1 w2</span>",
        '<span style="white-space:nowrap">no wrap</span>',
        '<span style="display:inline-block">ib</span>',
        '<span style="display:inline-block">two words</span>',
        img_tag,
    ]
    measurer = CellMeasurer()
    for _ in range(50):
        n_parts = rng.randint(2, 10)
        inner = "".join(rng.choice(tokens) for _ in range(n_parts))
        html_min = (
            "<style>body{margin:0}</style>"
            f'<div id="t" style="width:min-content">{inner}</div>'
        )
        html_zero = (
            f'<style>body{{margin:0}}</style><div id="t" style="width:0">{inner}</div>'
        )
        root_min = renderer.Page(dom.parse(html_min)).layout(
            width=640.0, measurer=measurer
        )
        div_min = root_min.children[0].children[0]
        min_w = div_min.content_box.width
        for line in div_min.lines:
            assert line.rect.width <= min_w + 1e-6

        root_zero = renderer.Page(dom.parse(html_zero)).layout(
            width=640.0, measurer=measurer
        )
        div_zero = root_zero.children[0].children[0]
        widest_zero = max((line.rect.width for line in div_zero.lines), default=0.0)
        assert abs(widest_zero - min_w) <= 1e-6
