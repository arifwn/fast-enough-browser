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
        "border",
        "border_box",
        "children",
        "element",
        "margin",
        "padding",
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
        "is_anonymous",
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
        pseudo_element: str | None = None,
        children: list[Box] | None = None,
    ) -> None:
        super().__init__(element, style, children)
        self.is_anonymous = is_anonymous
        self.is_inline_block = is_inline_block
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
    return (isinstance(box, BlockBox) and not box.is_inline_block) or (
        isinstance(box, ReplacedBox) and box.is_block
    )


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
    if pdisplay in _BLOCK_DISPLAYS:
        return BlockBox(element, pstyle, pseudo_element=pseudo, children=[text_box])
    if pdisplay in _INLINE_BLOCK_DISPLAYS:
        return BlockBox(
            element,
            pstyle,
            is_inline_block=True,
            pseudo_element=pseudo,
            children=[text_box],
        )
    return InlineBox(element, pstyle, pseudo_element=pseudo, children=[text_box])


def _is_whitespace_only_inline_run(run: list[Box]) -> bool:
    """Whether an inline run consists solely of collapsible whitespace text."""
    for box in run:
        if isinstance(box, TextBox):
            if box.style["white-space"] not in _COLLAPSIBLE_WS:
                return False
            if box.text.strip(" \t\r\n\f"):
                return False
        else:
            return False
    return True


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
                if not _is_whitespace_only_inline_run(inline_run):
                    if anon_style is None:
                        anon_style = _AnonymousStyle(block.style)
                    new_children.append(
                        BlockBox(
                            None,
                            anon_style,
                            is_anonymous=True,
                            children=inline_run,
                        )
                    )
                inline_run = []
            new_children.append(child)
        else:
            inline_run.append(child)

    if inline_run and not _is_whitespace_only_inline_run(inline_run):
        if anon_style is None:
            anon_style = _AnonymousStyle(block.style)
        new_children.append(
            BlockBox(
                None,
                anon_style,
                is_anonymous=True,
                children=inline_run,
            )
        )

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
                result.append(
                    InlineBox(
                        inline_box.element,
                        inline_box.style,
                        pseudo_element=inline_box.pseudo_element,
                        children=inline_run,
                    )
                )
                inline_run = []
            result.append(child)
        else:
            inline_run.append(child)
    if inline_run:
        result.append(
            InlineBox(
                inline_box.element,
                inline_box.style,
                pseudo_element=inline_box.pseudo_element,
                children=inline_run,
            )
        )
    return result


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
    #   ("enter", node, parent_box, parent_style, is_list_container)
    #   ("exit", element, box_or_none, parent_box, element_style, is_list_container)
    dummy_parent = BlockBox(None, root_style, is_anonymous=True)
    quote_depth = [0]
    # One ``[value, step]`` per list container: the ``list-item`` counter
    # and its increment (-1 for ``reversed(list-item)``).
    list_counters: list[list[int]] = [[0, 1]]
    stack: list[Any] = [("enter", doc_el, dummy_parent, root_style)]

    while stack:
        frame = stack.pop()
        kind = frame[0]

        if kind == "exit":
            _, element, box, parent_box, el_style, pushed_list = frame
            after_box = _pseudo_box(element, resolver, "::after", quote_depth)
            if after_box is not None:
                target = box if box is not None else parent_box
                target.children.append(after_box)

            if pushed_list:
                list_counters.pop()

            if isinstance(box, BlockBox):
                _finalize_block_children(box)
                parent_box.children.append(box)
            elif isinstance(box, InlineBox):
                parent_box.children.extend(_split_inline_around_blocks(box))
            continue

        # kind == "enter"
        _, node, parent_box, parent_style = frame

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

        local_name = node.local_name

        if display == "contents":
            children = list(node.child_nodes)
            pushed_list = local_name in ("ul", "ol", "menu")
            if pushed_list:
                list_counters.append(_list_counter(node, el_style))
            before_box = _pseudo_box(node, resolver, "::before", quote_depth)
            if before_box is not None:
                parent_box.children.append(before_box)
            stack.append(("exit", node, None, parent_box, el_style, pushed_list))
            for child in reversed(children):
                stack.append(("enter", child, parent_box, el_style))
            continue

        if local_name == "br":
            parent_box.children.append(LineBreakBox(node, el_style))
            continue

        if local_name == "img":
            img = None
            if image_loader is not None:
                src = node.get_attribute("src")
                if src is not None:
                    img = image_loader(src)
            if img is not None:
                parent_box.children.append(
                    ReplacedBox(
                        node,
                        el_style,
                        img,
                        is_block=(display in _BLOCK_DISPLAYS),
                    )
                )
            else:
                alt = node.get_attribute("alt")
                if alt:
                    parent_box.children.append(TextBox(node, el_style, f"[{alt}]"))
            continue

        is_block = display in _BLOCK_DISPLAYS
        is_inline_block = display in _INLINE_BLOCK_DISPLAYS
        box: Box = (
            BlockBox(node, el_style, is_inline_block=is_inline_block)
            if (is_block or is_inline_block)
            else InlineBox(node, el_style)
        )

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

        before_box = _pseudo_box(node, resolver, "::before", quote_depth)
        if before_box is not None:
            box.children.append(before_box)

        stack.append(("exit", node, box, parent_box, el_style, pushed_list))
        for child in reversed(list(node.child_nodes)):
            stack.append(("enter", child, box, el_style))

    if dummy_parent.children and isinstance(dummy_parent.children[0], BlockBox):
        return dummy_parent.children[0]
    return BlockBox(doc_el, root_style, children=dummy_parent.children)
