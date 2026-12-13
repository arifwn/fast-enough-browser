"""Tests for HTML 'align descendants' (<center>, <div align>, table cell align)."""

from __future__ import annotations

from fastenough import dom, renderer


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


def _layout(html: str, width: float = 400.0) -> renderer.BlockBox:
    doc = dom.parse(html)
    return renderer.Page(doc).layout(width=width)


def test_center_aligns_table_85_percent() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center><table id="t" width="85%"><tr><td>hi</td></tr></table></center>
        """,
        width=400.0,
    )
    tbl = _find_by_id(root, "t")
    assert tbl.border_box.width == 340.0
    assert tbl.border_box.x == 30.0


def test_center_aligns_fixed_width_div() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center><div id="d" style="width: 100px; height: 20px;"></div></center>
        """,
        width=400.0,
    )
    d = _find_by_id(root, "d")
    assert d.border_box.width == 100.0
    assert d.border_box.x == 150.0


def test_div_align_right_aligns_half_width_paragraph() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <div align="RIGHT"><p id="p" style="width: 50%;">hello</p></div>
        """,
        width=400.0,
    )
    p = _find_by_id(root, "p")
    assert p.border_box.width == 200.0
    assert p.border_box.x == 200.0


def test_nested_div_align_left_inside_center() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center>
          <div id="inner" align="left" style="width: 200px;">
            <div id="leaf" style="width: 80px; height: 10px;"></div>
          </div>
        </center>
        """,
        width=400.0,
    )
    inner = _find_by_id(root, "inner")
    leaf = _find_by_id(root, "leaf")
    # #inner has its own applicable align attribute, so <center> does not center it.
    assert inner.border_box.x == 0.0
    # #leaf inherits align=left from #inner (most deeply nested wins).
    assert leaf.border_box.x == 0.0


def test_auto_margin_unaffected_by_align_descendants() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center>
          <div id="d" style="width: 100px; margin-left: auto; margin-right: 0; height: 10px;"></div>
        </center>
        """,
        width=400.0,
    )
    d = _find_by_id(root, "d")
    assert d.border_box.x == 300.0


def test_own_align_attribute_blocks_ancestor_alignment() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center>
          <p id="p" align="left" style="width: 100px;">text</p>
        </center>
        """,
        width=400.0,
    )
    p = _find_by_id(root, "p")
    assert p.border_box.x == 0.0


def test_author_text_align_stops_block_centering() -> None:
    root = _layout(
        """
        <style>body { margin: 0; } center { text-align: left; }</style>
        <center><div id="d" style="width: 100px; height: 10px;"></div></center>
        """,
        width=400.0,
    )
    d = _find_by_id(root, "d")
    # The alignment is the computed ``-webkit-center``, so an author value
    # replaces it, as in Chrome.
    assert d.border_box.x == 0.0


def test_table_cell_align_right_aligns_block_children() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <table><tr><td align="right" style="width: 300px; padding: 0;">
          <div id="d" style="width: 100px; height: 10px;"></div>
        </td></tr></table>
        """,
        width=400.0,
    )
    d = _find_by_id(root, "d")
    assert d.border_box.x == 202.0


def test_div_align_justify_aligns_blocks_left() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center>
          <div align="justify">
            <div id="d" style="width: 100px; height: 10px;"></div>
          </div>
        </center>
        """,
        width=400.0,
    )
    d = _find_by_id(root, "d")
    assert d.border_box.x == 0.0


def test_overflowing_child_not_shifted_by_center() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center><div id="d" style="width: 500px; height: 10px;"></div></center>
        """,
        width=400.0,
    )
    d = _find_by_id(root, "d")
    assert d.border_box.x == 0.0


def test_floats_not_aligned_by_center() -> None:
    root = _layout(
        """
        <style>body { margin: 0; }</style>
        <center><div id="f" style="float: left; width: 100px; height: 10px;"></div></center>
        """,
        width=400.0,
    )
    f = _find_by_id(root, "f")
    assert f.border_box.x == 0.0
