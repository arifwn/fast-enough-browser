"""Box tree generation from a DOM document and computed CSS styles.

Walks the element tree iteratively with computed styles and builds boxes per
CSS Display 3 and CSS 2.2 chapter 9: block containers, inline boxes, text
runs, anonymous block boxes around inline content that sits beside blocks,
nothing for ``display: none``, children only for ``display: contents``,
``::before``/``::after`` generated text and ``::marker`` boxes for list
items. ``<br>`` is a forced line break, and ``<img>`` falls back to its
``alt`` text in brackets.

The traversal is iterative, so very deep documents do not exhaust the
Python stack.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from fastenough import css, dom
from fastenough.css import values

from .geometry import Edges, Rect

if TYPE_CHECKING:
    from .images import Image

__all__ = [
    "BlockBox",
    "Box",
    "InlineBox",
    "InlineBoxFragment",
    "InlineFragment",
    "LineBox",
    "LineBreakBox",
    "MarkerBox",
    "ReplacedBox",
    "TextBox",
    "build_box_tree",
]

_BLOCK_DISPLAYS = frozenset(
    {
        "block",
        "list-item",
        "flow-root",
        "table",
        "table-row-group",
        "table-header-group",
        "table-footer-group",
        "table-row",
        "table-cell",
        "table-column-group",
        "table-column",
        "table-caption",
        "flex",
        "grid",
        "ruby",
        "ruby-base-container",
        "ruby-text-container",
    }
)

_INLINE_BLOCK_DISPLAYS = frozenset(
    {"inline-block", "inline-flex", "inline-grid", "inline-table"}
)
_FLEX_DISPLAYS = frozenset({"flex", "inline-flex"})
_INLINE_LEVEL_DISPLAYS = frozenset(
    {"inline", "inline-block", "inline-table", "inline-flex", "inline-grid"}
)

_COLLAPSIBLE_WS = frozenset({"normal", "nowrap", "pre-line"})
# English typographic quotes for ``quotes: auto``; per-language quotes are a gap.
_DEFAULT_QUOTES: tuple[tuple[str, str], ...] = (
    ("\u201c", "\u201d"),
    ("\u2018", "\u2019"),
)
_TRANSPARENT = values.Color(0.0, 0.0, 0.0, alpha=0.0)
_BLACK = values.Color(0.0, 0.0, 0.0, alpha=1.0)
_EMPTY_FROZENSET: frozenset[str] = frozenset()

_ANONYMOUS_OVERRIDES: dict[str, Any] = {
    "display": "block",
    "margin-top": 0.0,
    "margin-right": 0.0,
    "margin-bottom": 0.0,
    "margin-left": 0.0,
    "padding-top": 0.0,
    "padding-right": 0.0,
    "padding-bottom": 0.0,
    "padding-left": 0.0,
    "border-top-width": 0.0,
    "border-right-width": 0.0,
    "border-bottom-width": 0.0,
    "border-left-width": 0.0,
    "border-top-style": "none",
    "border-right-style": "none",
    "border-bottom-style": "none",
    "border-left-style": "none",
    "width": "auto",
    "height": "auto",
    "min-width": "auto",
    "max-width": "none",
    "min-height": "auto",
    "max-height": "none",
    "box-sizing": "content-box",
    "background-color": _TRANSPARENT,
    "text-decoration-line": _EMPTY_FROZENSET,
    "text-indent": 0.0,
    "position": "static",
    "float": "none",
    "z-index": "auto",
    "opacity": 1.0,
    "transform": "none",
    "isolation": "auto",
    "mix-blend-mode": "normal",
    "filter": "none",
    "overflow-x": "visible",
    "overflow-y": "visible",
    "flex-direction": "row",
    "flex-wrap": "nowrap",
    "flex-grow": 0.0,
    "flex-shrink": 1.0,
    "flex-basis": "auto",
    "order": 0,
    "justify-content": "normal",
    "align-items": "normal",
    "align-self": "auto",
    "align-content": "normal",
    "row-gap": "normal",
    "column-gap": "normal",
}

_FALLBACK_STYLE_DICT: dict[str, Any] = {
    **_ANONYMOUS_OVERRIDES,
    "color": _BLACK,
    "font-weight": 400,
    "font-style": "normal",
    "white-space": "normal",
    "word-break": "normal",
    "overflow-wrap": "normal",
    "tab-size": values.Number(8.0),
    "text-transform": "none",
    "text-align": "start",
    "direction": "ltr",
    "list-style-type": "disc",
    "list-style-position": "outside",
    "quotes": "auto",
}

_ZERO_RECT = Rect(0.0, 0.0, 0.0, 0.0)
_ZERO_EDGES = Edges()


class _AnonymousStyle(Mapping[str, Any]):
    """Lightweight read-only style wrapper for anonymous block boxes."""

    __slots__ = ("_parent",)

    def __init__(self, parent: Mapping[str, Any]) -> None:
        self._parent = parent

    def __getitem__(self, key: str) -> Any:
        if key in _ANONYMOUS_OVERRIDES:
            return _ANONYMOUS_OVERRIDES[key]
        return self._parent[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._parent)

    def __len__(self) -> int:
        return len(self._parent)


class Box:
    """Base class for all nodes in the layout box tree."""

    __slots__ = (
        "abs_static_inline",
        "block_align",
        "border",
        "border_box",
        "children",
        "element",
        "has_abs_pos",
        "has_float",
        "has_paint_float",
        "has_stacking",
        "is_abs_pos",
        "is_flex_item",
        "is_float",
        "margin",
        "padding",
        "paint_clip",
        "style",
    )

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        children: list[Box] | None = None,
    ) -> None:
        self.element = element
        self.style = style
        self.children: list[Box] = children if children is not None else []
        self.border_box: Rect = _ZERO_RECT
        self.margin: Edges = _ZERO_EDGES
        self.border: Edges = _ZERO_EDGES
        self.padding: Edges = _ZERO_EDGES
        # Out of flow (CSS 2.2 §9.5, §9.6): the box keeps its place in the tree
        # but takes no space in its parent's flow.
        self.is_float: bool = False
        self.is_abs_pos: bool = False
        self.is_flex_item: bool = False
        self.abs_static_inline: bool = False
        # Whether a float lives in this box's subtree without crossing a
        # box that always establishes a block formatting context.
        self.has_float: bool = False
        # Whether a float lives in this box's subtree without crossing an
        # atomic paint boundary (float or inline-block).
        self.has_paint_float: bool = False
        # Whether an absolutely/fixed positioned box lives in this subtree.
        self.has_abs_pos: bool = False
        # Whether this non-root subtree has any positioned box or stacking context.
        self.has_stacking: bool = False
        # Effective containing-block clip rect (x0, y0, x1, y1) for positioned/SC painting.
        self.paint_clip: (
            tuple[float | None, float | None, float | None, float | None] | None
        ) = None
        self.block_align: str | None = None

    @property
    def out_of_flow(self) -> bool:
        """Whether the box is taken out of normal flow (float, absolute, or fixed)."""
        return self.is_float or self.is_abs_pos

    @property
    def padding_box(self) -> Rect:
        """The padding box rectangle in CSS pixels."""
        return self.border_box.inset(self.border)

    @property
    def content_box(self) -> Rect:
        """The content box rectangle in CSS pixels."""
        return self.border_box.inset(self.border).inset(self.padding)

    @property
    def margin_box(self) -> Rect:
        """The margin box rectangle in CSS pixels."""
        return self.border_box.expand(self.margin)


class InlineFragment:
    """A laid-out piece of inline content belonging to a :class:`LineBox`."""

    __slots__ = ("ancestors", "baseline", "box", "rect", "style", "text")

    def __init__(
        self,
        text: str,
        rect: Rect,
        style: Mapping[str, Any],
        box: Box,
        ancestors: tuple[InlineBox, ...] = (),
        baseline: float = 0.0,
    ) -> None:
        self.text = text
        self.rect = rect
        self.style = style
        self.box = box
        self.ancestors = ancestors
        self.baseline = baseline


class InlineBoxFragment:
    """One line-slice of a non-replaced :class:`InlineBox`."""

    __slots__ = ("baseline", "box", "is_first", "is_last", "rect")

    def __init__(
        self,
        box: InlineBox,
        rect: Rect,
        baseline: float = 0.0,
        *,
        is_first: bool = True,
        is_last: bool = True,
    ) -> None:
        self.box = box
        self.rect = rect
        self.baseline = baseline
        self.is_first = is_first
        self.is_last = is_last


class LineBox:
    """One horizontal line inside an inline formatting context."""

    __slots__ = ("baseline", "fragments", "inline_boxes", "rect")

    def __init__(
        self,
        rect: Rect,
        fragments: list[InlineFragment] | None = None,
        baseline: float = 0.0,
        inline_boxes: list[InlineBoxFragment] | None = None,
    ) -> None:
        self.rect = rect
        self.fragments: list[InlineFragment] = (
            fragments if fragments is not None else []
        )
        self.baseline = baseline
        self.inline_boxes: list[InlineBoxFragment] = (
            inline_boxes if inline_boxes is not None else []
        )


class MarkerBox(Box):
    """A ``::marker`` box for a ``display: list-item`` block."""

    __slots__ = ("custom_content", "is_outside", "list_style_type", "text")

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        text: str,
        *,
        is_outside: bool = True,
        list_style_type: str = "disc",
        custom_content: bool = False,
    ) -> None:
        super().__init__(element, style)
        self.text = text
        self.is_outside = is_outside
        self.list_style_type = list_style_type
        self.custom_content = custom_content


class BlockBox(Box):
    """A block-level or atomic inline-level block container box."""

    __slots__ = (
        "flex_items",
        "is_anonymous",
        "is_flex",
        "is_inline_block",
        "lines",
        "marker",
        "overflow_clip",
        "overflow_propagated",
        "pseudo_element",
    )

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        *,
        is_anonymous: bool = False,
        is_inline_block: bool = False,
        is_flex: bool = False,
        pseudo_element: str | None = None,
        children: list[Box] | None = None,
    ) -> None:
        super().__init__(element, style, children)
        self.is_anonymous = is_anonymous
        self.is_inline_block = is_inline_block
        self.is_flex = is_flex
        self.flex_items: list[Box] = []
        self.pseudo_element = pseudo_element
        self.lines: list[LineBox] = []
        self.marker: MarkerBox | None = None
        self.overflow_clip: int = 0
        self.overflow_propagated: BlockBox | None = None


class InlineBox(Box):
    """An inline-level container box (e.g. ``<span>``, ``<a>``, ``<em>``)."""

    __slots__ = ("pseudo_element",)

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        *,
        pseudo_element: str | None = None,
        children: list[Box] | None = None,
    ) -> None:
        super().__init__(element, style, children)
        self.pseudo_element = pseudo_element


class TextBox(Box):
    """A text run box."""

    __slots__ = ("text",)

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        text: str,
    ) -> None:
        super().__init__(element, style)
        self.text = text


class LineBreakBox(Box):
    """A forced line break box (``<br>``)."""

    __slots__ = ()


class ReplacedBox(Box):
    """A replaced element box (e.g. ``<img>`` with a decoded image)."""

    __slots__ = ("image", "is_block")

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        image: Image,
        *,
        is_block: bool = False,
    ) -> None:
        super().__init__(element, style)
        self.image = image
        self.is_block = is_block


def _is_block_level(box: Box) -> bool:
    if box.out_of_flow:
        return False
    return (isinstance(box, BlockBox) and not box.is_inline_block) or (
        isinstance(box, ReplacedBox) and box.is_block
    )


def _creates_stacking_context_style(style: Mapping[str, Any]) -> bool:
    """Whether ``style`` creates a stacking context on a non-root element."""
    pos = style["position"]
    if pos in ("fixed", "sticky"):
        return True
    if pos in ("absolute", "relative") and style["z-index"] != "auto":
        return True
    return (
        style["opacity"] < 1.0
        or style["transform"] != "none"
        or style["isolation"] == "isolate"
        or style["mix-blend-mode"] != "normal"
        or style["filter"] != "none"
    )


def _box_needs_stacking(box: Box) -> bool:
    if box.has_stacking or box.is_abs_pos:
        return True
    if box.is_flex_item and box.style["z-index"] != "auto":
        return True
    if isinstance(box, (BlockBox, InlineBox, ReplacedBox)):
        if box.style["position"] != "static":
            return True
        return _creates_stacking_context_style(box.style)
    return False


def _pre_blockify_inline(
    resolver: css.StyleResolver,
    element: Any,
    parent_style: Mapping[str, Any],
    pseudo: str | None = None,
) -> bool:
    """Return whether ``element`` was inline-level before blockification (CSS 2.2 §9.7)."""
    decl = resolver.cascaded_values(element, pseudo).get("display")
    if decl is None:
        return True
    val = decl.value
    if val in _INLINE_LEVEL_DISPLAYS:
        return True
    if val == "inherit":
        return parent_style["display"] in _INLINE_LEVEL_DISPLAYS
    return False


_ALWAYS_BFC_DISPLAYS = frozenset(
    {
        "flow-root",
        "flex",
        "grid",
        "table",
        "inline-block",
        "inline-flex",
        "inline-grid",
        "inline-table",
    }
)


def _adopt(parent: Box, child: Box) -> None:
    """Append ``child`` to ``parent`` and propagate out-of-flow/stacking flags."""
    parent.children.append(child)
    if child.is_float or (child.has_float and not _always_bfc(child)):
        parent.has_float = True
    if child.is_float or (
        child.has_paint_float
        and not child.is_flex_item
        and not (isinstance(child, BlockBox) and child.is_inline_block)
    ):
        parent.has_paint_float = True
    if child.is_abs_pos or child.has_abs_pos:
        parent.has_abs_pos = True
    if child.has_stacking or (child.is_flex_item and child.style["z-index"] != "auto"):
        parent.has_stacking = True


def _always_bfc(box: Box) -> bool:
    """Whether ``box`` always establishes a BFC, so floats inside stay inside."""
    if box.is_flex_item:
        return True
    if isinstance(box, BlockBox):
        return box.is_inline_block or box.style["display"] in _ALWAYS_BFC_DISPLAYS
    return isinstance(box, ReplacedBox)


def _to_alpha(index: int, *, upper: bool) -> str:
    """Convert a 1-based positive integer to alphabetic list numbering."""
    if index <= 0:
        return str(index)
    chars: list[str] = []
    base = ord("A") if upper else ord("a")
    n = index
    while n > 0:
        n -= 1
        chars.append(chr(base + (n % 26)))
        n //= 26
    chars.reverse()
    return "".join(chars)


_ROMAN_NUMERALS: tuple[tuple[int, str], ...] = (
    (1000, "M"),
    (900, "CM"),
    (500, "D"),
    (400, "CD"),
    (100, "C"),
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
)


def _to_roman(index: int, *, upper: bool) -> str:
    """Convert a 1-based positive integer to Roman numerals (fallback to decimal outside 1..3999)."""
    if index <= 0 or index >= 4000:
        return str(index)
    parts: list[str] = []
    n = index
    for value, numeral in _ROMAN_NUMERALS:
        while n >= value:
            parts.append(numeral)
            n -= value
    result = "".join(parts)
    return result if upper else result.lower()


def _list_counter(node: Any, style: Any) -> list[int]:
    """The ``[value, step]`` a list container starts its ``list-item`` counter at.

    Reads ``counter-reset: list-item N`` and ``reversed(list-item)`` (which
    ``<ol start>`` and ``<ol reversed>`` produce as presentational hints). A
    reversed counter without a value starts at the number of list items
    plus one, counted here as the container's ``li`` children (CSS Lists 3
    counts every list item the counter scope reaches).
    """
    reset = style["counter-reset"]
    if isinstance(reset, tuple):
        for name, value, is_reversed in reset:
            if name != "list-item":
                continue
            if not is_reversed:
                return [0 if value is None else value, 1]
            if value is None:
                value = 1 + sum(
                    1
                    for child in node.child_nodes
                    if getattr(child, "local_name", None) == "li"
                )
            return [value, -1]
    return [0, 1]


def _format_marker_text(list_style_type: str, index: int) -> str:
    """Format the default marker string for ``list_style_type`` and 1-based ``index``."""
    if list_style_type == "none":
        return ""
    if list_style_type == "disc":
        return "• "
    if list_style_type == "circle":
        return "◦ "
    if list_style_type == "square":
        return "▪ "
    if list_style_type == "decimal":
        return f"{index}. "
    if list_style_type in ("lower-alpha", "lower-latin"):
        return f"{_to_alpha(index, upper=False)}. "
    if list_style_type in ("upper-alpha", "upper-latin"):
        return f"{_to_alpha(index, upper=True)}. "
    if list_style_type == "lower-roman":
        return f"{_to_roman(index, upper=False)}. "
    if list_style_type == "upper-roman":
        return f"{_to_roman(index, upper=True)}. "
    return f"{index}. "


def _resolve_content_items(
    content: Any,
    quotes: Any,
    quote_depth: list[int],
) -> str | None:
    """Resolve a computed ``content`` value into a string, or ``None`` if no box."""
    if content in ("normal", "none") or not isinstance(content, tuple):
        return None
    pairs: tuple[tuple[str, str], ...]
    if quotes == "none":
        pairs = ()
    elif isinstance(quotes, tuple) and quotes:
        pairs = quotes
    else:
        pairs = _DEFAULT_QUOTES

    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, values.QuoteKeyword):
            kw = item.keyword
            if kw == "open-quote":
                if pairs:
                    pair = pairs[min(quote_depth[0], len(pairs) - 1)]
                    parts.append(pair[0])
                quote_depth[0] += 1
            elif kw == "close-quote":
                quote_depth[0] = max(0, quote_depth[0] - 1)
                if pairs:
                    pair = pairs[min(quote_depth[0], len(pairs) - 1)]
                    parts.append(pair[1])
            elif kw == "no-open-quote":
                quote_depth[0] += 1
            elif kw == "no-close-quote":
                quote_depth[0] = max(0, quote_depth[0] - 1)
    return "".join(parts)


def _pseudo_box(
    element: Any,
    resolver: css.StyleResolver,
    pseudo: str,
    quote_depth: list[int],
    parent_style: Mapping[str, Any] | None = None,
    parent_is_flex: bool = False,
) -> Box | None:
    """Build a ``::before`` or ``::after`` box if ``content`` generates one."""
    pstyle = resolver.computed_style(element, pseudo)
    pdisplay = pstyle["display"]
    if pdisplay == "none":
        return None
    text = _resolve_content_items(pstyle["content"], pstyle["quotes"], quote_depth)
    if text is None:
        return None
    text_box = TextBox(element, pstyle, text)
    if pstyle["position"] in ("absolute", "fixed"):
        abs_box = BlockBox(element, pstyle, pseudo_element=pseudo, children=[text_box])
        abs_box.is_abs_pos = True
        abs_box.has_stacking = True
        if parent_style is not None:
            abs_box.abs_static_inline = _pre_blockify_inline(
                resolver, element, parent_style, pseudo
            )
        return abs_box
    if pstyle["float"] != "none" and not parent_is_flex:
        floated = BlockBox(element, pstyle, pseudo_element=pseudo, children=[text_box])
        floated.is_float = True
        if pstyle["position"] != "static" or _creates_stacking_context_style(pstyle):
            floated.has_stacking = True
        return floated
    is_flex_pseudo = pdisplay in _FLEX_DISPLAYS
    if pdisplay in _BLOCK_DISPLAYS or parent_is_flex:
        b: Box = BlockBox(
            element,
            pstyle,
            is_flex=is_flex_pseudo,
            pseudo_element=pseudo,
            children=[text_box],
        )
    elif pdisplay in _INLINE_BLOCK_DISPLAYS:
        b = BlockBox(
            element,
            pstyle,
            is_inline_block=True,
            is_flex=is_flex_pseudo,
            pseudo_element=pseudo,
            children=[text_box],
        )
    else:
        b = InlineBox(element, pstyle, pseudo_element=pseudo, children=[text_box])
    if parent_is_flex:
        b.is_flex_item = True
    if (
        pstyle["position"] != "static"
        or _creates_stacking_context_style(pstyle)
        or (parent_is_flex and pstyle["z-index"] != "auto")
    ):
        b.has_stacking = True
    return b


def _is_whitespace_only_inline_run(run: list[Box]) -> bool:
    """Whether an inline run consists solely of collapsible whitespace text.

    Out-of-flow boxes (floats and absolutely positioned) do not count as content.
    """
    for box in run:
        if box.out_of_flow:
            continue
        if isinstance(box, TextBox):
            if box.style["white-space"] not in _COLLAPSIBLE_WS:
                return False
            if box.text.strip(" \t\r\n\f"):
                return False
        else:
            return False
    return True


def _propagate_inline_run_flags(target: Box, run: list[Box]) -> None:
    """Propagate float, abs-pos, and stacking flags from ``run`` onto ``target``."""
    target.has_float = any(
        b.is_float or (b.has_float and not _always_bfc(b)) for b in run
    )
    target.has_paint_float = any(
        b.is_float
        or (b.has_paint_float and not (isinstance(b, BlockBox) and b.is_inline_block))
        for b in run
    )
    target.has_abs_pos = any(b.is_abs_pos or b.has_abs_pos for b in run)
    target.has_stacking = any(b.has_stacking for b in run)


def _finalize_flex_children(block: BlockBox) -> None:
    """Wrap inline runs in anonymous block flex items and record ``flex_items``."""
    children = block.children
    if not children:
        block.flex_items = []
        return

    new_children: list[Box] = []
    inline_run: list[Box] = []
    anon_style: Mapping[str, Any] | None = None

    def _flush_run() -> None:
        nonlocal anon_style
        if not inline_run:
            return
        if not _is_whitespace_only_inline_run(inline_run):
            if anon_style is None:
                anon_style = _AnonymousStyle(block.style)
            wrapper = BlockBox(
                None,
                anon_style,
                is_anonymous=True,
                children=list(inline_run),
            )
            wrapper.is_flex_item = True
            _propagate_inline_run_flags(wrapper, wrapper.children)
            new_children.append(wrapper)
        inline_run.clear()

    for child in children:
        if child.is_abs_pos:
            new_children.append(child)
        elif isinstance(child, (BlockBox, ReplacedBox)) and child.is_flex_item:
            _flush_run()
            new_children.append(child)
        else:
            inline_run.append(child)

    _flush_run()

    items: list[Box] = []
    has_nonzero_order = False
    for child in new_children:
        if child.is_abs_pos:
            continue
        child.is_flex_item = True
        if child.style["z-index"] != "auto":
            child.has_stacking = True
            block.has_stacking = True
        if child.style["order"] != 0:
            has_nonzero_order = True
        items.append(child)

    if has_nonzero_order and len(items) > 1:
        items.sort(key=lambda item: item.style["order"])

    block.children = new_children
    block.flex_items = items


def _finalize_block_children(block: BlockBox) -> None:
    """Wrap inline runs in anonymous ``BlockBox``es when ``block`` also has blocks."""
    children = block.children
    if not children:
        return
    has_block = False
    for child in children:
        if _is_block_level(child):
            has_block = True
            break
    if not has_block:
        return

    new_children: list[Box] = []
    inline_run: list[Box] = []
    anon_style: Mapping[str, Any] | None = None

    for child in children:
        if _is_block_level(child):
            if inline_run:
                if _is_whitespace_only_inline_run(inline_run):
                    # Out-of-flow boxes between blocks stay direct children (no wrapper).
                    new_children.extend(b for b in inline_run if b.out_of_flow)
                else:
                    if anon_style is None:
                        anon_style = _AnonymousStyle(block.style)
                    wrapper = BlockBox(
                        None,
                        anon_style,
                        is_anonymous=True,
                        children=inline_run,
                    )
                    _propagate_inline_run_flags(wrapper, inline_run)
                    new_children.append(wrapper)
                inline_run = []
            new_children.append(child)
        else:
            inline_run.append(child)

    if inline_run:
        if _is_whitespace_only_inline_run(inline_run):
            new_children.extend(b for b in inline_run if b.out_of_flow)
        else:
            if anon_style is None:
                anon_style = _AnonymousStyle(block.style)
            wrapper = BlockBox(
                None,
                anon_style,
                is_anonymous=True,
                children=inline_run,
            )
            _propagate_inline_run_flags(wrapper, inline_run)
            new_children.append(wrapper)

    block.children = new_children


def _split_inline_around_blocks(inline_box: InlineBox) -> list[Box]:
    """Break an ``InlineBox`` around any ``BlockBox`` children (CSS 2.2 §9.2.1.1)."""
    children = inline_box.children
    has_block = False
    for child in children:
        if _is_block_level(child):
            has_block = True
            break
    if not has_block:
        return [inline_box]

    result: list[Box] = []
    inline_run: list[Box] = []
    for child in children:
        if _is_block_level(child):
            if inline_run:
                split_ib = InlineBox(
                    inline_box.element,
                    inline_box.style,
                    pseudo_element=inline_box.pseudo_element,
                    children=inline_run,
                )
                _propagate_inline_run_flags(split_ib, inline_run)
                result.append(split_ib)
                inline_run = []
            result.append(child)
        else:
            inline_run.append(child)
    if inline_run:
        split_ib = InlineBox(
            inline_box.element,
            inline_box.style,
            pseudo_element=inline_box.pseudo_element,
            children=inline_run,
        )
        _propagate_inline_run_flags(split_ib, inline_run)
        result.append(split_ib)
    return result


_HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
_ALIGNING_ATTR_TAGS = frozenset({"div", "thead", "tbody", "tfoot", "tr", "td", "th"})
_ALIGN_MAP: dict[str, str] = {
    "center": "center",
    "middle": "center",
    "left": "left",
    "justify": "left",
    "right": "right",
}


def _is_html_element(el: Any) -> bool:
    ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
    return ns is None or ns == _HTML_NAMESPACE


def _align_for_element(el: Any) -> str | None:
    """Return the HTML 'align descendants' mode introduced by ``el``, if any."""
    if not _is_html_element(el):
        return None
    tag = el.local_name
    if tag == "center":
        return "center"
    if tag in _ALIGNING_ATTR_TAGS:
        raw = el.get_attribute("align")
        if raw is not None and raw.isascii():
            return _ALIGN_MAP.get(raw.lower())
    return None


def _has_applicable_align(el: Any) -> bool:
    """Whether ``el`` has an HTML ``align`` attribute that applies to it."""
    if not _is_html_element(el):
        return False
    raw = el.get_attribute("align")
    if raw is None or not raw.isascii():
        return False
    val = raw.lower()
    tag = el.local_name
    if tag in ("thead", "tbody", "tfoot", "tr", "td", "th"):
        return val in ("left", "right", "center", "middle", "justify", "absmiddle")
    if tag == "div":
        return val in ("left", "right", "center", "middle", "justify")
    if tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6"):
        return val in ("left", "right", "center", "justify")
    if tag in ("table", "hr", "legend"):
        return val in ("left", "right", "center")
    if tag == "caption":
        return val in ("top", "bottom", "left", "right")
    if tag in ("embed", "iframe", "img", "object") or (
        tag == "input" and (el.get_attribute("type") or "").lower() == "image"
    ):
        return val in (
            "left",
            "right",
            "top",
            "baseline",
            "texttop",
            "absmiddle",
            "abscenter",
            "bottom",
            "center",
            "middle",
        )
    return False


def build_box_tree(
    document: Any,
    resolver: css.StyleResolver,
    *,
    image_loader: Callable[[str], Image | None] | None = None,
) -> BlockBox:
    """Build the layout box tree for ``document`` using ``resolver``."""
    doc_el = document.document_element
    if doc_el is None:
        return BlockBox(None, _FALLBACK_STYLE_DICT, is_anonymous=True)

    root_style = resolver.computed_style(doc_el)
    if root_style["display"] == "none":
        return BlockBox(doc_el, root_style)

    # Iterative pre-order / post-order stack.
    # Frame kinds:
    #   ("enter", node, parent_box, parent_style, block_align)
    #   ("exit", element, box_or_none, parent_box, element_style, is_list_container)
    dummy_parent = BlockBox(None, root_style, is_anonymous=True)
    quote_depth = [0]
    # One ``[value, step]`` per list container: the ``list-item`` counter
    # and its increment (-1 for ``reversed(list-item)``).
    list_counters: list[list[int]] = [[0, 1]]
    stacking_style_cache: dict[int, bool] = {}
    stack: list[Any] = [("enter", doc_el, dummy_parent, root_style, None)]

    while stack:
        frame = stack.pop()
        kind = frame[0]

        if kind == "exit":
            _, element, box, parent_box, el_style, pushed_list = frame
            target_parent = box if box is not None else parent_box
            after_box = _pseudo_box(
                element,
                resolver,
                "::after",
                quote_depth,
                parent_style=el_style,
                parent_is_flex=isinstance(target_parent, BlockBox)
                and target_parent.is_flex,
            )
            if after_box is not None:
                _adopt(target_parent, after_box)

            if pushed_list:
                list_counters.pop()

            if isinstance(box, BlockBox):
                if box.is_flex:
                    _finalize_flex_children(box)
                else:
                    _finalize_block_children(box)
                _adopt(parent_box, box)
            elif isinstance(box, InlineBox):
                parent_box.children.extend(_split_inline_around_blocks(box))
                if box.has_float:
                    parent_box.has_float = True
                if box.has_paint_float:
                    parent_box.has_paint_float = True
                if box.has_abs_pos:
                    parent_box.has_abs_pos = True
                if box.has_stacking:
                    parent_box.has_stacking = True
            continue

        # kind == "enter"
        _, node, parent_box, parent_style, block_align = frame

        if isinstance(node, dom.Text):
            if node.data:
                parent_box.children.append(TextBox(node, parent_style, node.data))
            continue

        if not hasattr(node, "local_name"):
            # Comment, ProcessingInstruction, etc.
            continue

        el_style = resolver.computed_style(node)
        display = el_style["display"]
        if display == "none":
            continue

        sid = id(el_style)
        style_stacking = stacking_style_cache.get(sid)
        if style_stacking is None:
            style_stacking = el_style[
                "position"
            ] != "static" or _creates_stacking_context_style(el_style)
            stacking_style_cache[sid] = style_stacking

        local_name = node.local_name

        parent_is_flex = isinstance(parent_box, BlockBox) and parent_box.is_flex

        if display == "contents":
            children = list(node.child_nodes)
            pushed_list = local_name in ("ul", "ol", "menu")
            if pushed_list:
                list_counters.append(_list_counter(node, el_style))
            before_box = _pseudo_box(
                node,
                resolver,
                "::before",
                quote_depth,
                parent_style=parent_style,
                parent_is_flex=parent_is_flex,
            )
            if before_box is not None:
                _adopt(parent_box, before_box)
            stack.append(("exit", node, None, parent_box, el_style, pushed_list))
            child_align = (
                None if parent_is_flex else (_align_for_element(node) or block_align)
            )
            for child in reversed(children):
                stack.append(("enter", child, parent_box, el_style, child_align))
            continue

        is_abs_pos = (
            el_style["position"] in ("absolute", "fixed")
            and parent_box is not dummy_parent
        )
        is_float = (
            not is_abs_pos
            and not parent_is_flex
            and el_style["float"] != "none"
            and parent_box is not dummy_parent
        )
        if local_name == "br":
            if parent_is_flex and not is_abs_pos:
                br_box = BlockBox(
                    node,
                    el_style,
                    children=[LineBreakBox(node, el_style)],
                )
                br_box.is_flex_item = True
                br_box.has_stacking = style_stacking or (el_style["z-index"] != "auto")
                _adopt(parent_box, br_box)
            else:
                parent_box.children.append(LineBreakBox(node, el_style))
            continue

        if local_name == "img":
            img = None
            if image_loader is not None:
                src = node.get_attribute("src")
                if src is not None:
                    img = image_loader(src)
            if img is not None:
                replaced = ReplacedBox(
                    node,
                    el_style,
                    img,
                    is_block=(display in _BLOCK_DISPLAYS)
                    or is_float
                    or is_abs_pos
                    or parent_is_flex,
                )
                replaced.is_float = is_float
                replaced.is_abs_pos = is_abs_pos
                replaced.is_flex_item = parent_is_flex and not is_abs_pos
                replaced.has_stacking = style_stacking or (
                    replaced.is_flex_item and el_style["z-index"] != "auto"
                )
                if is_abs_pos:
                    replaced.abs_static_inline = _pre_blockify_inline(
                        resolver, node, parent_style
                    )
                if (
                    replaced.is_block
                    and not is_float
                    and not is_abs_pos
                    and not replaced.is_flex_item
                    and block_align is not None
                    and not _has_applicable_align(node)
                ):
                    replaced.block_align = block_align
                _adopt(parent_box, replaced)
            else:
                alt = node.get_attribute("alt")
                if alt:
                    alt_text = TextBox(node, el_style, f"[{alt}]")
                    if is_float or is_abs_pos or (parent_is_flex and not is_abs_pos):
                        alt_box = BlockBox(node, el_style)
                        alt_box.is_float = is_float
                        alt_box.is_abs_pos = is_abs_pos
                        alt_box.is_flex_item = parent_is_flex and not is_abs_pos
                        alt_box.has_stacking = style_stacking or (
                            alt_box.is_flex_item and el_style["z-index"] != "auto"
                        )
                        if is_abs_pos:
                            alt_box.abs_static_inline = _pre_blockify_inline(
                                resolver, node, parent_style
                            )
                        alt_box.children.append(alt_text)
                        _adopt(parent_box, alt_box)
                    else:
                        parent_box.children.append(alt_text)
            continue

        is_block = display in _BLOCK_DISPLAYS
        is_inline_block = display in _INLINE_BLOCK_DISPLAYS
        is_flex = display in _FLEX_DISPLAYS
        box: Box = (
            BlockBox(
                node,
                el_style,
                is_inline_block=(
                    is_inline_block
                    and not is_float
                    and not is_abs_pos
                    and not parent_is_flex
                ),
                is_flex=is_flex,
            )
            if (is_block or is_inline_block or is_float or is_abs_pos or parent_is_flex)
            else InlineBox(node, el_style)
        )
        box.is_float = is_float
        box.is_abs_pos = is_abs_pos
        box.is_flex_item = parent_is_flex and not is_abs_pos
        box.has_stacking = style_stacking or (
            box.is_flex_item and el_style["z-index"] != "auto"
        )
        if is_abs_pos:
            box.abs_static_inline = _pre_blockify_inline(resolver, node, parent_style)
        if (
            isinstance(box, BlockBox)
            and not box.is_inline_block
            and not is_float
            and not is_abs_pos
            and not box.is_flex_item
            and block_align is not None
            and not _has_applicable_align(node)
        ):
            box.block_align = block_align

        if display == "list-item" and isinstance(box, BlockBox):
            counter = list_counters[-1]
            counter[0] += counter[1]
            counter_set = el_style["counter-set"]
            if isinstance(counter_set, tuple):
                for name, value in counter_set:
                    if name == "list-item":
                        counter[0] = value
            idx = counter[0]
            marker_style = resolver.computed_style(node, "::marker")
            marker_content = marker_style["content"]
            list_style_type = marker_style["list-style-type"]
            custom_text = _resolve_content_items(
                marker_content, marker_style["quotes"], quote_depth
            )
            if custom_text is not None:
                marker_text = custom_text
                custom_content = True
            else:
                marker_text = _format_marker_text(list_style_type, idx)
                custom_content = False

            if marker_text:
                is_outside = marker_style["list-style-position"] != "inside"
                marker_box = MarkerBox(
                    node,
                    marker_style,
                    marker_text,
                    is_outside=is_outside,
                    list_style_type=list_style_type,
                    custom_content=custom_content,
                )
                if is_outside:
                    box.marker = marker_box
                else:
                    box.children.append(marker_box)

        pushed_list = local_name in ("ul", "ol", "menu")
        if pushed_list:
            list_counters.append(_list_counter(node, el_style))

        before_box = _pseudo_box(
            node,
            resolver,
            "::before",
            quote_depth,
            parent_style=el_style,
            parent_is_flex=is_flex,
        )
        if before_box is not None:
            _adopt(box, before_box)

        stack.append(("exit", node, box, parent_box, el_style, pushed_list))
        child_align = None if is_flex else (_align_for_element(node) or block_align)
        for child in reversed(list(node.child_nodes)):
            stack.append(("enter", child, box, el_style, child_align))

    if dummy_parent.children and isinstance(dummy_parent.children[0], BlockBox):
        return dummy_parent.children[0]
    return BlockBox(doc_el, root_style, children=dummy_parent.children)
