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
from fastenough.css.properties import used_scheme_is_dark
from fastenough.utils.microsyntax import parse_integer, parse_non_negative_integer
from fastenough.utils.progress import _Work
from fastenough.utils.url import resolve_url

from . import forms
from ._counter_styles import marker_text as _counter_marker_text
from ._counters import Counters, counter_ops
from ._gradient_geometry import GRADIENT_TYPES
from ._masking import NO_MASK, has_mask
from ._sources import ImageSources, apply_density, corrected_size
from ._transforms import has_transform
from .geometry import Edges, NaturalSize, Rect
from .images.decoder import BUILTIN_MIME_TYPES
from .layout._ratio import style_ratio, style_ratio_is_auto
from .layout.text import COLLAPSIBLE
from .svg import (
    SVG_NAMESPACE,
    SvgContext,
    SvgImage,
    build_svg_tree,
    svg_accessible_name,
    svg_viewbox_ratio,
)
from .svg._tree import build_id_map, resolve_clip_path_refs

if TYPE_CHECKING:
    from .images import Image

__all__ = [
    "BlockBox",
    "Box",
    "ControlBox",
    "FieldsetInfo",
    "InlineBox",
    "InlineBoxFragment",
    "InlineFragment",
    "LineBox",
    "LineBreakBox",
    "MarkerBox",
    "ReplacedBox",
    "TextBox",
    "build_box_tree",
    "control_part_style",
    "restyle",
]

_BLOCK_DISPLAYS = frozenset(
    {
        "block",
        "list-item",
        "flow-root",
        "flow-root list-item",
        "block ruby",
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
    {
        "inline-block",
        "inline-flex",
        "inline-grid",
        "inline-table",
        "inline flow-root list-item",
    }
)
_FLEX_DISPLAYS = frozenset({"flex", "inline-flex"})
_GRID_DISPLAYS = frozenset({"grid", "inline-grid"})
_TABLE_ROLE_MAP: dict[str, str] = {
    "table": "table",
    "inline-table": "table",
    "table-caption": "caption",
    "table-row-group": "row-group",
    "table-header-group": "header-group",
    "table-footer-group": "footer-group",
    "table-row": "row",
    "table-cell": "cell",
    "table-column-group": "column-group",
    "table-column": "column",
}
_TABLE_INTERNAL_ROLES = frozenset(
    {
        "caption",
        "row-group",
        "header-group",
        "footer-group",
        "row",
        "cell",
        "column-group",
        "column",
    }
)
_INLINE_LEVEL_DISPLAYS = frozenset(
    {
        "inline list-item",
        "inline flow-root list-item",
        "inline",
        "inline-block",
        "inline-table",
        "inline-flex",
        "inline-grid",
    }
)

# English typographic quotes for ``quotes: auto``; per-language quotes are a gap.
_DEFAULT_QUOTES: tuple[tuple[str, str], ...] = (
    ("\u201c", "\u201d"),
    ("\u2018", "\u2019"),
)
_TRANSPARENT = values.Color(0.0, 0.0, 0.0, alpha=0.0)
_BLACK = values.Color(0.0, 0.0, 0.0, alpha=1.0)
_EMPTY_FROZENSET: frozenset[str] = frozenset()

# ``white-space: pre``, for the text a form control shows.
_PREFORMATTED = {"white-space-collapse": "preserve", "text-wrap-mode": "nowrap"}

_CONTENT_IMAGE_VALUE_TYPES = (values.URL, values.ImageSet, *GRADIENT_TYPES)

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
    # Not inherited, so the parent's box paints these, once.
    "background-image": (),
    "box-shadow": (),
    "aspect-ratio": "auto",
    "border-top-left-radius": (0.0, 0.0),
    "border-top-right-radius": (0.0, 0.0),
    "border-bottom-right-radius": (0.0, 0.0),
    "border-bottom-left-radius": (0.0, 0.0),
    "outline-style": "none",
    "clip-path": "none",
    "mask-image": NO_MASK,
    "text-decoration-line": _EMPTY_FROZENSET,
    "text-indent": 0.0,
    "position": "static",
    "float": "none",
    "z-index": "auto",
    "opacity": 1.0,
    "transform": "none",
    "translate": "none",
    "rotate": "none",
    "scale": "none",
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

_CONTENT_IMAGE_OVERRIDES: dict[str, Any] = {
    **_ANONYMOUS_OVERRIDES,
    "display": "inline",
    "vertical-align": "baseline",
}

_FALLBACK_STYLE_DICT: dict[str, Any] = {
    **_ANONYMOUS_OVERRIDES,
    "color": _BLACK,
    "font-weight": 400,
    "font-style": "normal",
    "white-space-collapse": "collapse",
    "text-wrap-mode": "wrap",
    "text-wrap-style": "auto",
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


_TABLE_WRAPPER_OVERRIDES: dict[str, Any] = {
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
    "background-color": _TRANSPARENT,
    "background-image": None,
    "width": "auto",
    "height": "auto",
    "min-width": "auto",
    "max-width": "none",
    "min-height": "auto",
    "max-height": "none",
    "overflow-x": "visible",
    "overflow-y": "visible",
    "box-sizing": "content-box",
}

_TABLE_INNER_OVERRIDES: dict[str, Any] = {
    "margin-top": 0.0,
    "margin-right": 0.0,
    "margin-bottom": 0.0,
    "margin-left": 0.0,
    "float": "none",
    "clear": "none",
    "position": "static",
    "z-index": "auto",
    "opacity": 1.0,
    "transform": "none",
    "translate": "none",
    "rotate": "none",
    "scale": "none",
    "isolation": "auto",
    "mix-blend-mode": "normal",
    "filter": "none",
    # The table wrapper box is masked, not the table inside it again.
    "mask-image": NO_MASK,
}


class _TableWrapperStyle(Mapping[str, Any]):
    """Read-only style wrapper for a table wrapper box (CSS 2.2 §17.4)."""

    __slots__ = ("_table_style",)

    def __init__(self, table_style: Mapping[str, Any]) -> None:
        self._table_style = table_style

    def __getitem__(self, key: str) -> Any:
        if key in _TABLE_WRAPPER_OVERRIDES:
            return _TABLE_WRAPPER_OVERRIDES[key]
        return self._table_style[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._table_style)

    def __len__(self) -> int:
        return len(self._table_style)


class _TableInnerStyle(Mapping[str, Any]):
    """Read-only style wrapper for the inner table box (CSS 2.2 §17.4)."""

    __slots__ = ("_table_style",)

    def __init__(self, table_style: Mapping[str, Any]) -> None:
        self._table_style = table_style

    def __getitem__(self, key: str) -> Any:
        if key in _TABLE_INNER_OVERRIDES:
            return _TABLE_INNER_OVERRIDES[key]
        return self._table_style[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._table_style)

    def __len__(self) -> int:
        return len(self._table_style)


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
        "is_grid_item",
        "margin",
        "padding",
        "paint_clip",
        "scroll_anchor",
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
        self.is_grid_item: bool = False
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
        #: What holds the box in the view while the page scrolls
        #: (:mod:`~fastenough.renderer._scrolling`), set by positioning.
        self.scroll_anchor: Any = None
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
    """One horizontal line inside an inline formatting context.

    ``baseline`` is the line's own baseline, the one its block gives to flex,
    grid and table rows. With ``shifted``, ``vertical-align`` has moved
    something: the ``baseline`` of a fragment or an inline box fragment is its
    own, and may differ from the line's.
    """

    __slots__ = (
        "baseline",
        "ellipsis",
        "fragments",
        "inline_boxes",
        "rect",
        "room",
        "shifted",
    )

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
        self.shifted = False
        # The left and right edge of the space the line had, from ``rect.x``.
        self.room = (0.0, 0.0)
        self.ellipsis: LineEllipsis | None = None


class LineEllipsis:
    """Where the painting of a line is cut and what is drawn instead.

    ``text`` is ``None`` for the default ellipsis, ``style`` that of the
    block and ``source`` its element. With ``clamped`` the ellipsis is drawn
    also when the line fits, after its last character. ``room`` is the line's
    own, and ``rtl`` cuts at the left edge.
    """

    __slots__ = ("cache", "clamped", "room", "rtl", "source", "style", "text")

    def __init__(
        self,
        text: str | None,
        style: Mapping[str, Any],
        source: Any,
        room: tuple[float, float],
        *,
        clamped: bool = False,
    ) -> None:
        self.text = text
        self.style = style
        self.source = source
        self.room = room
        self.clamped = clamped
        self.rtl = style["direction"] == "rtl"
        self.cache: tuple[Any, list[InlineFragment]] | None = None


class MarkerBox(Box):
    """A ``::marker`` box for a ``display: list-item`` block."""

    __slots__ = (
        "custom_content",
        "gap",
        "is_list_style_image",
        "is_outside",
        "items",
        "list_style_type",
        "text",
    )

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        text: str,
        *,
        is_outside: bool = True,
        list_style_type: str = "disc",
        custom_content: bool = False,
        items: tuple[Any, ...] = (),
        gap: float = 0.0,
        is_list_style_image: bool = False,
    ) -> None:
        super().__init__(element, style)
        self.text = text
        self.is_outside = is_outside
        self.list_style_type = list_style_type
        self.custom_content = custom_content
        self.items = items
        self.gap = gap
        self.is_list_style_image = is_list_style_image


class BlockBox(Box):
    """A block-level or atomic inline-level block container box."""

    __slots__ = (
        "clip_paths",
        "dark",
        "fieldset",
        "flex_items",
        "grid_geometry",
        "grid_items",
        "is_anonymous",
        "is_flex",
        "is_grid",
        "is_inline_block",
        "is_legend",
        "lines",
        "marker",
        "overflow_clip",
        "overflow_propagated",
        "pseudo_element",
        "table_data",
        "table_role",
        "table_rowspan",
        "table_span",
    )

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        *,
        is_anonymous: bool = False,
        is_inline_block: bool = False,
        is_flex: bool = False,
        is_grid: bool = False,
        pseudo_element: str | None = None,
        table_role: str | None = None,
        table_span: int = 1,
        table_rowspan: int = 1,
        children: list[Box] | None = None,
    ) -> None:
        super().__init__(element, style, children)
        self.is_anonymous = is_anonymous
        self.is_inline_block = is_inline_block
        self.is_flex = is_flex
        self.flex_items: list[Box] = []
        self.is_grid = is_grid
        self.grid_items: list[Box] = []
        self.grid_geometry: Any = None
        self.pseudo_element = pseudo_element
        self.table_role = table_role
        self.table_span = table_span
        self.table_rowspan = table_rowspan
        self.table_data: Any = None
        self.lines: list[LineBox] = []
        self.marker: MarkerBox | None = None
        self.overflow_clip: int = 0
        self.overflow_propagated: BlockBox | None = None
        # Set on the box of a ``<fieldset>``, and on its rendered legend.
        self.fieldset: FieldsetInfo | None = None
        self.clip_paths: Mapping[str, Any] | None = None
        self.is_legend = False
        # The used color scheme is dark; set on the root box, whose canvas
        # it colours, and on form controls, whose widgets it colours.
        self.dark = False

    @property
    def padding_box(self) -> Rect:
        """The padding box; a fieldset's starts below its rendered legend."""
        box = self.border_box.inset(self.border)
        spill = 0.0 if self.fieldset is None else self.fieldset.spill
        if not spill:
            return box
        return Rect(box.x, box.y + spill, box.width, max(0.0, box.height - spill))


class FieldsetInfo:
    """What a ``<fieldset>`` box needs beyond a block (step 6c-3).

    With a rendered legend the box has two children, the legend and the
    anonymous fieldset content box. Layout fills in how the top border is
    painted.
    """

    __slots__ = ("cells", "gap", "legend_top", "offset", "rendered", "spill")

    def __init__(self, *, rendered: bool, cells: bool) -> None:
        self.rendered = rendered
        # Built for a character grid: the legend takes a row of its own.
        self.cells = cells
        # How far the legend reaches below the top border, where the legend
        # starts, how far the border and background start below the top of
        # the border box, and the legend's horizontal range relative to the
        # border box.
        self.spill = 0.0
        self.legend_top = 0.0
        self.offset = 0.0
        self.gap: tuple[float, float] | None = None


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
    """A replaced element box (e.g. ``<img>``, ``content: <image>``).

    ``natural`` is the size layout works with, which belongs to the box: it is
    the pixel size of ``image`` unless a ``srcset`` or ``image-set()`` density
    corrects it. ``gradient`` holds a computed CSS gradient when the box
    represents a gradient rather than a bitmap image; ``image`` is ``None`` for
    a gradient or an image whose size is known and which cannot be drawn (SVG,
    where ``alt`` is drawn inside the box). ``is_content_item`` marks an
    anonymous replaced item inside ``::before`` or ``::after`` ``content``.
    """

    __slots__ = (
        "alt",
        "gradient",
        "image",
        "is_block",
        "is_content_item",
        "natural",
        "svg",
        "svg_image",
    )

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        image: Image | None,
        *,
        is_block: bool = False,
        natural: NaturalSize | None = None,
        alt: str = "",
        gradient: Any = None,
        is_content_item: bool = False,
        svg: Any = None,
        svg_image: SvgImage | None = None,
    ) -> None:
        super().__init__(element, style)
        if natural is None:
            if gradient is not None:
                natural = NaturalSize(None, None, None)
            elif svg_image is not None:
                natural = svg_image.natural
            elif image is None:
                raise ValueError("a box without an image needs a natural size")
            else:
                natural = corrected_size(image.width, image.height, 1.0)
        self.image = image
        self.gradient = gradient
        self.natural = natural
        self.alt = alt
        self.is_block = is_block
        self.is_content_item = is_content_item
        self.svg = svg
        self.svg_image = svg_image


class ControlBox(BlockBox):
    """A form control, or one row of a list box (step 6c-2).

    Its content is built from the control's state, except for a ``<button>``
    whose children are laid out as they are.
    """

    __slots__ = (
        "cells",
        "checked",
        "columns",
        "disabled",
        "kind",
        "labels",
        "natural",
        "parts",
        "rows",
        "state",
    )

    def __init__(
        self,
        element: Any,
        style: Mapping[str, Any],
        kind: str,
        *,
        cells: bool = False,
        is_anonymous: bool = False,
        is_inline_block: bool = False,
        is_flex: bool = False,
        is_grid: bool = False,
    ) -> None:
        super().__init__(
            element,
            style,
            is_anonymous=is_anonymous,
            is_inline_block=is_inline_block,
            is_flex=is_flex,
            is_grid=is_grid,
        )
        self.kind = kind
        # Built for a character grid (``CellMeasurer``).
        self.cells = cells
        self.columns = 0
        self.rows = 1
        self.checked = False
        self.disabled = False
        # ``(label, indent, bold)`` of everything a select can show.
        self.labels: list[tuple[str, float, bool]] = []
        # What a file input, range, color input, ``<progress>`` or ``<meter>``
        # shows, as ``forms`` returns it.
        self.state: Any = None
        # ``(measurer, (width, height))``, filled in by layout.
        self.natural: tuple[Any, tuple[float | None, float | None]] | None = None
        # The lines of an edited text field with where their text starts in the
        # value (``_edit.field_lines``), kept when lines or text are cut away.
        self.parts: list[Any] | None = None


_HIDDEN: Mapping[str, Any] = {"visibility": "hidden"}


def any_table_part_visible(table_box: Box, table_data: Any) -> bool:
    """Whether a table or any of its cells is visible, and so are its grid lines."""
    return table_box.style["visibility"] == "visible" or any(
        cell.box.style["visibility"] == "visible" for cell in table_data.cells
    )


class _OverrideStyle(Mapping[str, Any]):
    """``base`` with some computed values replaced. ``stretched`` names the
    size properties that were ``stretch`` (their value is then the percentage
    that fills the containing block), for the layout that must treat them as
    ``auto`` while sizing from content."""

    __slots__ = ("_base", "_overrides", "stretched")

    def __init__(
        self,
        base: Mapping[str, Any],
        overrides: Mapping[str, Any],
        stretched: frozenset[str] = frozenset(),
    ) -> None:
        self._base = base
        self._overrides = overrides
        self.stretched = stretched

    def __getitem__(self, key: str) -> Any:
        if key in self._overrides:
            return self._overrides[key]
        return self._base[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._base)

    def __len__(self) -> int:
        return len(self._base)


_WEBKIT_BOXES = {"-webkit-box": "flex", "-webkit-inline-box": "inline-flex"}


def _webkit_box_style(style: Mapping[str, Any]) -> Mapping[str, Any]:
    """The flex container that stands in for a ``-webkit-box`` that does not
    clamp lines: one line in the direction of ``-webkit-box-orient``. The
    other ``-webkit-box-*`` properties are not supported."""
    vertical = style["-webkit-box-orient"] in ("vertical", "block-axis")
    return _OverrideStyle(
        style,
        {
            "display": _WEBKIT_BOXES[style["display"]],
            "flex-direction": "column" if vertical else "row",
            "flex-wrap": "nowrap",
            "align-items": "normal",
            "justify-content": "normal",
        },
    )


def _legacy_box_items(block: BlockBox) -> None:
    """Make the items of a ``-webkit-box`` ``flex: none``."""
    rigid = {"flex-grow": 0.0, "flex-shrink": 0.0, "flex-basis": "auto"}
    for item in block.flex_items:
        style = item.style
        if isinstance(style, _OverrideStyle):
            item.style = _OverrideStyle(style._base, {**style._overrides, **rigid})
        else:
            item.style = _OverrideStyle(style, rigid)


def restyle(box: BlockBox, overrides: Mapping[str, Any]) -> None:
    """Replace more computed values of a box that already has some replaced."""
    style = box.style
    assert isinstance(style, _OverrideStyle)
    box.style = _OverrideStyle(style._base, {**style._overrides, **overrides})


def control_part_style(
    style: Mapping[str, Any], overrides: Mapping[str, Any]
) -> Mapping[str, Any]:
    """The style of something inside a control: inherited values only."""
    return _OverrideStyle(_AnonymousStyle(style), overrides)


# Text mode is 8 by 16 pixels a cell.
_CELL = 8.0
_SELECTED_ROW = values.Color(206, 206, 206)
_DISABLED_ROW = values.Color(118, 118, 118)
_MAX_LIST_ROWS = 1000
_CONTROL_ELEMENTS = frozenset(
    {"input", "button", "textarea", "select", "progress", "meter"}
)
# Controls drawn as a bar or a swatch rather than as text.
_GAUGES = frozenset({"range", "color", "progress", "meter"})
# Displays that leave a control a block; every other one makes it an atomic
# inline box (a control is never a non-atomic inline box).
_CONTROL_BLOCK_DISPLAYS = frozenset(
    {"block", "flow-root", "list-item", "flex", "grid", "table"}
)


def _cell_control_style(style: Mapping[str, Any], kind: str) -> Mapping[str, Any]:
    """The style of a control in text mode.

    Borders are dropped and the padding becomes the cells the brackets take,
    so a control is visible and never overlaps its neighbours.
    """
    side = 0.0
    if kind in ("text", "password", "textarea", "select", "list") or kind in _GAUGES:
        side = _CELL
    elif kind in ("button", "button-element"):
        side = 2 * _CELL
    overrides: dict[str, Any] = {
        "border-top-width": 0.0,
        "border-right-width": 0.0,
        "border-bottom-width": 0.0,
        "border-left-width": 0.0,
        "padding-top": 0.0,
        "padding-bottom": 0.0,
        "padding-left": side,
        "padding-right": side,
    }
    if kind in ("checkbox", "radio"):
        overrides["width"] = "auto"
        overrides["height"] = "auto"
    if kind in ("color", "progress", "meter"):
        # The user-agent sheet's pixel sizes are not whole cells.
        font_size = style["font-size"]
        default_w, default_h = {
            "color": (50.0, 27.0),
            "progress": (10 * font_size, font_size),
            "meter": (5 * font_size, font_size),
        }[kind]
        if style["width"] == default_w:
            overrides["width"] = "auto"
        if style["height"] == default_h:
            overrides["height"] = "auto"
    if kind in ("checkbox", "radio", "range"):
        # A margin narrower than a cell would round up to a whole one.
        for name in ("margin-left", "margin-right"):
            margin = style[name]
            if isinstance(margin, float) and 0.0 < margin < _CELL:
                overrides[name] = 0.0
    return _OverrideStyle(style, overrides)


def _control_text(box: ControlBox, style: Mapping[str, Any], text: str) -> None:
    if text:
        box.children.append(TextBox(box.element, style, text))


def _fill_control(box: ControlBox, resolver: css.StyleResolver) -> None:
    """Build the inside of a control other than ``<button>`` from its state."""
    element = box.element
    kind = box.kind
    single_line = control_part_style(box.style, _PREFORMATTED)
    box.dark = _used_dark(box.style, resolver)

    def placeholder_style(overrides: Mapping[str, Any]) -> Mapping[str, Any]:
        return _OverrideStyle(
            resolver.computed_style(element, "::placeholder"), overrides
        )

    if kind in ("text", "password", "button"):
        text, is_placeholder = forms.shown_value(element)
        if box.cells and kind == "password" and not is_placeholder:
            text = "*" * len(text)
        style = placeholder_style(_PREFORMATTED) if is_placeholder else single_line
        _control_text(box, style, text)
        if kind != "button":
            box.columns = forms.size_attribute(element, "size", 20)
    elif kind == "textarea":
        text, is_placeholder = forms.text_area_value(element)
        style = (
            placeholder_style({})
            if is_placeholder
            else control_part_style(box.style, {})
        )
        _control_text(box, style, text)
        box.columns = forms.size_attribute(element, "cols", 20)
        box.rows = forms.size_attribute(element, "rows", 2)
    elif kind == "select":
        options = forms.select_options(element)
        box.labels = [(o.label, 0.0, False) for o in options if not o.is_group]
        selected = forms.selected_option(options)
        if selected is not None:
            _control_text(box, single_line, selected.label)
    elif kind == "list":
        _fill_list_box(box)
    elif kind == "file":
        _fill_file(box, resolver)
    elif kind in _GAUGES:
        box.disabled = forms.is_disabled(element)
        read = {
            "range": forms.range_position,
            "color": forms.color_value,
            "progress": forms.progress_position,
            "meter": forms.meter_state,
        }[kind]
        box.state = read(element)
    elif kind in ("checkbox", "radio"):
        box.checked = forms.is_checked(element)
        box.disabled = forms.is_disabled(element)
        if box.cells:
            if kind == "checkbox":
                mark = "[x]" if box.checked else "[ ]"
            else:
                mark = "(*)" if box.checked else "( )"
            _control_text(box, single_line, mark)


def _fill_file(box: ControlBox, resolver: css.StyleResolver) -> None:
    """A button styled by ``::file-selector-button``, then the file name."""
    element = box.element
    button_text, label = forms.file_labels(element)
    style = resolver.computed_style(element, "::file-selector-button")
    button = None
    if style["display"] != "none":
        overrides: dict[str, Any] = {"display": "inline-block"}
        if box.cells:
            style = _cell_control_style(style, "button")
            # One cell between the button and the name.
            overrides["margin-left"] = 0.0
            overrides["margin-right"] = _CELL
        button = ControlBox(
            element,
            _OverrideStyle(style, overrides),
            "button-element",
            cells=box.cells,
            is_inline_block=True,
        )
        button.dark = box.dark
        _control_text(button, control_part_style(button.style, {}), button_text)
        box.children.append(button)
    box.state = (button, button_text, label)
    _control_text(box, control_part_style(box.style, _PREFORMATTED), label)


def _fill_list_box(box: ControlBox) -> None:
    element = box.element
    box.rows = forms.select_rows(element)
    options = forms.select_options(element)
    indent = 2 * _CELL if box.cells else 20.0
    shown = max(box.rows, _MAX_LIST_ROWS)
    # Like Chrome, scroll so that the first selected option is in view.
    first = next((i for i, o in enumerate(options) if o.selected), 0)
    start = max(0, first - box.rows + 1)
    for option in options:
        offset = indent if option.in_group else 0.0
        box.labels.append((option.label, offset, option.is_group))
    visible = options[start : start + shown]
    for number in range(max(box.rows, len(visible))):
        option = visible[number] if number < len(visible) else None
        overrides: dict[str, Any] = {
            "display": "block",
            **_PREFORMATTED,
            "padding-left": 0.0 if box.cells else 2.0,
            "padding-right": 0.0 if box.cells else 2.0,
            "padding-bottom": 0.0 if box.cells else 1.0,
        }
        if option is not None:
            if option.in_group:
                overrides["padding-left"] += indent
            if option.is_group:
                overrides["font-weight"] = 700
            if option.disabled:
                overrides["color"] = _DISABLED_ROW
            if option.selected:
                overrides["background-color"] = _SELECTED_ROW
        row = ControlBox(
            element,
            control_part_style(box.style, overrides),
            "option",
            cells=box.cells,
            is_anonymous=True,
        )
        row.dark = box.dark
        if option is not None:
            _control_text(row, control_part_style(row.style, {}), option.label)
        box.children.append(row)


def _rendered_legend(element: Any, resolver: css.StyleResolver) -> Any:
    """The first ``<legend>`` child that is neither floated nor positioned."""
    for child in element.child_nodes:
        if getattr(child, "local_name", None) != "legend":
            continue
        if not _is_html_element(child):
            continue
        style = resolver.computed_style(child)
        if style["display"] in ("none", "contents"):
            continue
        if style["float"] == "none" and style["position"] not in ("absolute", "fixed"):
            return child
    return None


# Properties of a fieldset that its content box takes over, beyond the
# inherited ones. Everything else it paints or is sized by stays outside.
_FIELDSET_CONTENT_RESET: Mapping[str, Any] = {
    "background-color": values.Color(0, 0, 0, 0.0),
    "background-image": "none",
    "border-top-width": 0.0,
    "border-right-width": 0.0,
    "border-bottom-width": 0.0,
    "border-left-width": 0.0,
    "box-sizing": "border-box",
    "container-type": "normal",
    "width": "auto",
    "min-width": "auto",
    "max-width": "none",
    "height": "auto",
    "min-height": "auto",
    "max-height": "none",
    "position": "static",
    "float": "none",
    "clear": "none",
    "opacity": 1.0,
    "transform": "none",
    "translate": "none",
    "rotate": "none",
    "scale": "none",
    "z-index": "auto",
    "filter": "none",
    "isolation": "auto",
    "mix-blend-mode": "normal",
    "aspect-ratio": "auto",
    "mask-image": NO_MASK,
    # The fieldset's decoration already reaches the content box.
    "text-decoration-line": "none",
}


def _fieldset_content_style(
    style: Mapping[str, Any], display: str
) -> Mapping[str, Any]:
    """The style of the anonymous fieldset content box.

    It takes the fieldset's padding and cancels it with negative margins, so
    it covers the fieldset's padding box while the fieldset's own sizing still
    counts the padding once. Layout replaces percentages with lengths.
    """
    overrides = dict(_FIELDSET_CONTENT_RESET)
    overrides["display"] = display
    for side in ("top", "right", "bottom", "left"):
        padding = style[f"padding-{side}"]
        if not isinstance(padding, float):
            padding = 0.0
        overrides[f"padding-{side}"] = padding
        overrides[f"margin-{side}"] = -padding
    return _OverrideStyle(style, overrides)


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
        or has_transform(style)
        or style["isolation"] == "isolate"
        or style["mix-blend-mode"] != "normal"
        or style["filter"] != "none"
        or style["clip-path"] != "none"
        or has_mask(style)
    )


def _box_needs_stacking(box: Box) -> bool:
    if box.has_stacking or box.is_abs_pos:
        return True
    if (box.is_flex_item or box.is_grid_item) and box.style["z-index"] != "auto":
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
        "flow-root list-item",
        "inline flow-root list-item",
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
        and not (child.is_flex_item or child.is_grid_item)
        and not (isinstance(child, BlockBox) and child.is_inline_block)
    ):
        parent.has_paint_float = True
    if child.is_abs_pos or child.has_abs_pos:
        parent.has_abs_pos = True
    if child.has_stacking or (
        (child.is_flex_item or child.is_grid_item) and child.style["z-index"] != "auto"
    ):
        parent.has_stacking = True


def container_type_info(style: Mapping[str, Any]) -> tuple[bool, bool]:
    """Return ``(has_inline_or_size, has_size)`` parsed from ``container-type``."""
    ct = style["container-type"]
    if ct == "normal":
        return False, False
    has_size = ct == "size" or ct.startswith("size ")
    has_inline = has_size or ct == "inline-size" or ct.startswith("inline-size ")
    return has_inline, has_size


_NON_CONTAINER_TABLE_ROLES = frozenset(
    {
        "wrapper",
        "table",
        "row",
        "row-group",
        "header-group",
        "footer-group",
        "column",
        "column-group",
        "cell",
    }
)


def accepts_size_containment(box: Box) -> bool:
    """Whether ``box`` applies size containment and qualifies as a size container."""
    if isinstance(box, BlockBox):
        return not (box.is_anonymous or box.table_role in _NON_CONTAINER_TABLE_ROLES)
    return isinstance(box, (ReplacedBox, ControlBox))


def container_size_axes(box: Box) -> tuple[bool, bool]:
    """Return ``(x_contained, y_contained)`` size containment axes for ``box``."""
    if not accepts_size_containment(box):
        return False, False
    has_inline, has_size = container_type_info(box.style)
    if not has_inline:
        return False, False
    if has_size:
        return True, True
    if box.style["writing-mode"] != "horizontal-tb":
        return False, True
    return True, False


def effective_replaced_natural(box: ReplacedBox) -> NaturalSize:
    """Return ``box.natural`` adjusted for ``container-type`` size containment."""
    x_cont, y_cont = container_size_axes(box)
    natural = box.natural
    if not x_cont and not y_cont:
        return natural
    ratio_natural = _with_style_ratio(
        NaturalSize(
            0.0 if x_cont else natural.width,
            0.0 if y_cont else natural.height,
            None,
        ),
        box.style,
    )
    if ratio_natural.ratio is not None:
        return NaturalSize(
            0.0 if x_cont else None,
            0.0 if y_cont else None,
            ratio_natural.ratio,
        )
    return ratio_natural


def _always_bfc(box: Box) -> bool:
    """Whether ``box`` always establishes a BFC, so floats inside stay inside."""
    if box.is_flex_item or box.is_grid_item or isinstance(box, ControlBox):
        return True
    x_cont, y_cont = container_size_axes(box)
    if x_cont or y_cont:
        return True
    if isinstance(box, BlockBox):
        if box.table_role in ("wrapper", "table", "cell", "caption"):
            return True
        if box.fieldset is not None or box.is_legend:
            return True
        return box.is_inline_block or box.style["display"] in _ALWAYS_BFC_DISPLAYS
    return isinstance(box, ReplacedBox)


def _with_style_ratio(natural: NaturalSize, style: Mapping[str, Any]) -> NaturalSize:
    """``natural`` with the preferred ratio ``aspect-ratio`` asks for: its own
    for ``auto`` (when the content has one) and no change for a degenerate
    ratio, the given one otherwise (CSS Box Sizing 4 §5)."""
    ratio = style_ratio(style)
    if ratio is None or (natural.ratio is not None and style_ratio_is_auto(style)):
        return natural
    return NaturalSize(natural.width, natural.height, ratio)


_STRETCH_KEYWORDS = frozenset({"stretch", "-webkit-fill-available"})
_STRETCH_NAMES = frozenset(
    {"width", "min-width", "max-width", "height", "min-height", "max-height"}
)
_STRETCH_PROPERTIES = (
    "width",
    "min-width",
    "max-width",
    "height",
    "min-height",
    "max-height",
    "flex-basis",
)


def _has_stretch(style: Mapping[str, Any]) -> bool:
    """Whether a size property of ``style`` is ``stretch``."""
    for name in _STRETCH_PROPERTIES:
        if style[name] in _STRETCH_KEYWORDS:
            return True
    return False


def _stretch_fill(
    style: Mapping[str, Any],
    vertical: bool,
    insets: bool,
    zero_start: bool,
    zero_end: bool,
) -> Any:
    """The size that fills the containing block (CSS Sizing 4 §6.1): its
    size less the margins, the insets of an absolutely positioned box and,
    for ``box-sizing: content-box``, the padding and borders.

    That is a percentage of the containing block, less lengths, which every
    layout mode already resolves for ``width: <percentage>``: against the
    containing block, the grid area or the flex container, and with an
    indefinite height treated as ``auto``. ``zero_start`` and ``zero_end``
    leave out a margin that collapses with the parent's.
    """
    percent = 100.0
    pixels = 0.0
    content_box = style["box-sizing"] != "border-box"
    sides = ("top", "bottom") if vertical else ("left", "right")
    for index, side in enumerate(sides):
        names = [f"margin-{side}"]
        if insets:
            names.append(side)
        if content_box:
            names.append(f"padding-{side}")
            names.append(f"border-{side}-width")
        for name in names:
            if name == f"margin-{side}" and (zero_end if index else zero_start):
                continue
            value = style[name]
            if isinstance(value, (int, float)):
                pixels += value
            elif isinstance(value, values.Percentage):
                percent -= value.value
    if pixels == 0.0:
        return values.Percentage(max(percent, 0.0))
    return values.Calc(("sum", (values.Percentage(percent), -pixels)), minimum=0.0)


def _stretch_style(
    style: Mapping[str, Any], parent_style: Mapping[str, Any] | None
) -> Mapping[str, Any]:
    """``style`` with each ``stretch`` size resolved to what fills the
    containing block (see ``_stretch_fill``)."""
    insets = style["position"] in ("absolute", "fixed")
    overrides: dict[str, Any] = {}
    for name in _STRETCH_PROPERTIES:
        if style[name] not in _STRETCH_KEYWORDS:
            continue
        vertical = name.endswith("height")
        if name == "flex-basis":
            vertical = (
                parent_style is not None
                and parent_style["display"] in ("flex", "inline-flex")
                and parent_style["flex-direction"] in ("column", "column-reverse")
            )
        zero_start = zero_end = False
        if (
            vertical
            and not insets
            and style["float"] == "none"
            and style["display"] in _COLLAPSING_DISPLAYS
            and parent_style is not None
            and parent_style["display"] in ("block", "list-item")
            and parent_style["overflow-y"] == "visible"
            and parent_style["float"] == "none"
            and parent_style["position"] not in ("absolute", "fixed")
        ):
            zero_start = (
                parent_style["border-top-width"] == 0
                and parent_style["padding-top"] == 0
            )
            zero_end = (
                parent_style["border-bottom-width"] == 0
                and parent_style["padding-bottom"] == 0
            )
        # A margin that collapses with the parent's takes no room from the
        # size; the box keeps it.
        overrides[name] = _stretch_fill(style, vertical, insets, zero_start, zero_end)
    return _OverrideStyle(style, overrides, frozenset(overrides) & _STRETCH_NAMES)


# Block-level boxes whose margins can collapse with their parent's.
_COLLAPSING_DISPLAYS = frozenset({"block", "list-item", "flow-root", "table"})

_LIST_CONTAINERS = frozenset({"ol", "ul", "menu"})


def _with_list_reset(ops: Any, node: Any, local_name: str) -> Any:
    """``ops`` with the ``list-item`` reset every list owner makes.

    Chrome starts that counter for ``ol``, ``ul`` and ``menu`` whatever the
    style says (an author ``counter-reset: b`` replaces the user-agent
    ``counter-reset: list-item``, yet ``counters(list-item)`` still nests), so
    a reset that does not name ``list-item`` gets the one the attributes give.
    """
    reset, increment, set_ = ops if ops is not None else ((), (), ())
    if any(name == "list-item" for name, _, _ in reset):
        return ops
    start = None
    reversed_ = False
    if local_name == "ol":
        raw = node.get_attribute("start")
        start = None if raw is None else parse_integer(raw)
        reversed_ = node.get_attribute("reversed") is not None
    if reversed_:
        entry = ("list-item", None if start is None else start + 1, True)
    else:
        entry = ("list-item", 0 if start is None else start - 1, False)
    return ((*reset, entry), increment, set_)


_LIST_ITEM_DISPLAYS = frozenset({"list-item", "flow-root list-item"})


def _generated_marker_text(list_style_type: Any, index: int, ascii: bool) -> str:
    """The marker string of ``list-style-type`` for the ``list-item`` counter
    value ``index``: the counter text and its suffix, or a ``<string>`` as it is."""
    if isinstance(list_style_type, values.MarkerString):
        return list_style_type.value
    return _counter_marker_text(index, list_style_type, ascii=ascii)


def _resolve_css_image(
    item: Any,
    resolver: css.StyleResolver,
    image_types: frozenset[str],
    load_fn: Callable[[str, str | None], Image | SvgImage | NaturalSize | None] | None,
) -> tuple[str, Any, NaturalSize | None] | None:
    """Resolve a CSS ``<image>`` value into ``(kind, payload, natural)`` or ``None``."""
    density = 1.0
    if isinstance(item, values.ImageSet):
        option = values.select_image_option(
            item, resolver.media.resolution, image_types
        )
        if option is None:
            return None
        item, density = option.image, option.dppx
    if isinstance(item, GRADIENT_TYPES):
        return ("gradient", item, None)
    if isinstance(item, values.URL):
        if load_fn is None:
            return None
        found = load_fn(item.value, item.base)
        if found is None:
            return None
        if isinstance(found, SvgImage):
            return ("svg_image", found, apply_density(found.natural, density))
        if isinstance(found, NaturalSize):
            return ("svg", None, apply_density(found, density))
        return ("image", found, corrected_size(found.width, found.height, density))
    return None


def _single_content_image(content: Any) -> tuple[Any, tuple | None] | None:
    """Return ``(image_value, alt_items)`` if ``content`` is a single ``<image>``."""
    alt_items: tuple | None = None
    if isinstance(content, values.ContentWithAlt):
        alt_items = content.alt
        content = content.items
    if not isinstance(content, tuple) or len(content) != 1:
        return None
    item = content[0]
    if isinstance(item, _CONTENT_IMAGE_VALUE_TYPES):
        return item, alt_items
    return None


def _resolve_content_items(
    content: Any,
    quotes: Any,
    quote_depth: list[int],
    counters: Counters,
) -> str | None:
    """Resolve a computed ``content`` value into a string, or ``None`` if no box."""
    if isinstance(content, values.ContentWithAlt):
        content = content.items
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
        elif isinstance(item, values.CounterValue):
            parts.append(counters.text(item.name, item.style))
        elif isinstance(item, values.CountersValue):
            parts.append(counters.texts(item.name, item.separator, item.style))
    return "".join(parts)


def _build_content_sequence(
    items: tuple,
    alt_items: tuple | None,
    element: Any,
    style: Mapping[str, Any],
    quote_depth: list[int],
    counters: Counters,
    resolver: css.StyleResolver,
    image_types: frozenset[str],
    load_fn: Callable[[str, str | None], Image | SvgImage | NaturalSize | None] | None,
    *,
    cells: bool = False,
    is_content_item: bool = True,
    work: _Work | None = None,
) -> tuple[list[str | ReplacedBox], bool, bool]:
    """Resolve ``content`` items into a list of strings and ``ReplacedBox``es.

    Returns ``(resolved_items, saw_image, loaded_any)``.
    """
    quotes = style["quotes"]
    pairs: tuple[tuple[str, str], ...]
    if quotes == "none":
        pairs = ()
    elif isinstance(quotes, tuple) and quotes:
        pairs = quotes
    else:
        pairs = _DEFAULT_QUOTES

    alt_text = ""
    if alt_items is not None:
        alt_text = (
            _resolve_content_items(alt_items, quotes, quote_depth, counters) or ""
        )

    out: list[str | ReplacedBox] = []
    parts: list[str] = []
    saw_image = False
    loaded_any = False
    had_failed = False
    child_style: Mapping[str, Any] | None = None

    def _flush() -> None:
        if parts:
            out.append("".join(parts))
            parts.clear()

    for idx, item in enumerate(items):
        if work is not None and idx and not idx & 63:
            work.tick()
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
        elif isinstance(item, values.CounterValue):
            parts.append(counters.text(item.name, item.style))
        elif isinstance(item, values.CountersValue):
            parts.append(counters.texts(item.name, item.separator, item.style))
        elif isinstance(item, _CONTENT_IMAGE_VALUE_TYPES):
            saw_image = True
            if cells and load_fn is None:
                had_failed = True
                continue
            resolved = _resolve_css_image(item, resolver, image_types, load_fn)
            if resolved is None:
                had_failed = True
                continue
            kind, payload, natural = resolved
            if cells and kind in ("svg", "gradient") and alt_text:
                had_failed = True
                continue
            _flush()
            if child_style is None:
                child_style = _OverrideStyle(style, _CONTENT_IMAGE_OVERRIDES)
            if kind == "gradient":
                rep = ReplacedBox(
                    element,
                    child_style,
                    None,
                    gradient=payload,
                    natural=NaturalSize(None, None, None),
                    is_content_item=is_content_item,
                )
            elif kind == "svg_image":
                rep = ReplacedBox(
                    element,
                    child_style,
                    None,
                    natural=natural,
                    alt=alt_text,
                    is_content_item=is_content_item,
                    svg_image=payload,
                )
            elif kind == "svg":
                rep = ReplacedBox(
                    element,
                    child_style,
                    None,
                    natural=natural,
                    alt=alt_text,
                    is_content_item=is_content_item,
                )
            else:
                rep = ReplacedBox(
                    element,
                    child_style,
                    payload,
                    natural=natural,
                    is_content_item=is_content_item,
                )
            out.append(rep)
            loaded_any = True

    _flush()
    if had_failed and not loaded_any and alt_text:
        if not out:
            out.append(f"[{alt_text}]")
        else:
            out.insert(0, f"[{alt_text}]")
    return out, saw_image, loaded_any


def _pseudo_box(
    element: Any,
    resolver: css.StyleResolver,
    pseudo: str,
    quote_depth: list[int],
    counters: Counters,
    parent_style: Mapping[str, Any] | None = None,
    parent_is_flex: bool = False,
    parent_is_grid: bool = False,
    *,
    image_types: frozenset[str] = BUILTIN_MIME_TYPES,
    load_fn: Callable[[str, str | None], Image | NaturalSize | None] | None = None,
    cells: bool = False,
    work: _Work | None = None,
) -> Box | None:
    """Build a ``::before`` or ``::after`` box if ``content`` generates one."""
    pstyle = resolver.computed_style(element, pseudo)
    pdisplay = pstyle["display"]
    if pdisplay == "none":
        return None
    raw_content = pstyle["content"]
    alt_items: tuple | None = None
    if isinstance(raw_content, values.ContentWithAlt):
        alt_items = raw_content.alt
        content = raw_content.items
    else:
        content = raw_content
    if not isinstance(content, tuple):
        return None
    if pdisplay in _WEBKIT_BOXES:
        pstyle = _webkit_box_style(pstyle)
        pdisplay = pstyle["display"]
    # A pseudo-element with a box is a child of its element, so the counters it
    # makes belong to the element's frame.
    ops = counter_ops(pstyle, False)
    counters.frames.append(None)
    if ops is not None:
        counters.apply(ops, element)
    resolved_items, saw_image, _ = _build_content_sequence(
        content,
        alt_items,
        element,
        pstyle,
        quote_depth,
        counters,
        resolver,
        image_types,
        load_fn,
        cells=cells,
        is_content_item=True,
        work=work,
    )
    counters.pop_frame()
    if not resolved_items and not saw_image:
        resolved_items = [""]
    children: list[Box] = [
        TextBox(element, pstyle, item) if isinstance(item, str) else item
        for item in resolved_items
    ]
    if pstyle["position"] in ("absolute", "fixed"):
        abs_box = BlockBox(element, pstyle, pseudo_element=pseudo, children=children)
        abs_box.is_abs_pos = True
        abs_box.has_stacking = True
        if parent_style is not None:
            abs_box.abs_static_inline = _pre_blockify_inline(
                resolver, element, parent_style, pseudo
            )
        return abs_box
    parent_is_fg = parent_is_flex or parent_is_grid
    if pstyle["float"] != "none" and not parent_is_fg:
        floated = BlockBox(element, pstyle, pseudo_element=pseudo, children=children)
        floated.is_float = True
        if pstyle["position"] != "static" or _creates_stacking_context_style(pstyle):
            floated.has_stacking = True
        return floated
    is_flex_pseudo = pdisplay in _FLEX_DISPLAYS
    is_grid_pseudo = pdisplay in _GRID_DISPLAYS
    raw_table_role = _TABLE_ROLE_MAP.get(pdisplay)
    pseudo_table_role = (
        raw_table_role if raw_table_role is not None and not parent_is_fg else None
    )
    if pdisplay in _BLOCK_DISPLAYS or parent_is_fg:
        b: Box = BlockBox(
            element,
            pstyle,
            is_flex=is_flex_pseudo,
            is_grid=is_grid_pseudo,
            pseudo_element=pseudo,
            table_role=pseudo_table_role,
            children=children,
        )
    elif pdisplay in _INLINE_BLOCK_DISPLAYS:
        b = BlockBox(
            element,
            pstyle,
            is_inline_block=True,
            is_flex=is_flex_pseudo,
            is_grid=is_grid_pseudo,
            pseudo_element=pseudo,
            table_role=pseudo_table_role,
            children=children,
        )
    else:
        b = InlineBox(element, pstyle, pseudo_element=pseudo, children=children)
    if parent_is_flex:
        b.is_flex_item = True
    if parent_is_grid:
        b.is_grid_item = True
    if (
        pstyle["position"] != "static"
        or _creates_stacking_context_style(pstyle)
        or (parent_is_fg and pstyle["z-index"] != "auto")
    ):
        b.has_stacking = True
    if isinstance(b, BlockBox) and b.table_role == "table":
        return _wrap_table_box(b, is_inline_table=(pdisplay == "inline-table"))
    return b


def _is_whitespace_only_inline_run(run: list[Box]) -> bool:
    """Whether an inline run consists solely of collapsible whitespace text.

    Out-of-flow boxes (floats and absolutely positioned) do not count as content.
    """
    for box in run:
        if box.out_of_flow:
            continue
        if isinstance(box, TextBox):
            if box.style["white-space-collapse"] not in COLLAPSIBLE:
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


def _finalize_flex_or_grid_children(block: BlockBox) -> None:
    """Wrap inline runs in anonymous block items and record ``flex_items``/``grid_items``."""
    children = block.children
    is_grid = block.is_grid
    if not children:
        if is_grid:
            block.grid_items = []
        else:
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
            if is_grid:
                wrapper.is_grid_item = True
            else:
                wrapper.is_flex_item = True
            _propagate_inline_run_flags(wrapper, wrapper.children)
            new_children.append(wrapper)
        inline_run.clear()

    for child in children:
        if child.is_abs_pos:
            new_children.append(child)
        elif isinstance(child, (BlockBox, ReplacedBox)) and (
            child.is_grid_item if is_grid else child.is_flex_item
        ):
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
        if is_grid:
            child.is_grid_item = True
        else:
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
    if is_grid:
        block.grid_items = items
    else:
        block.flex_items = items
        base = getattr(block.style, "_base", block.style)
        if base["display"] in _WEBKIT_BOXES:
            _legacy_box_items(block)


def _is_irrelevant_table_ws(box: Box) -> bool:
    """Whether ``box`` is collapsible whitespace-only text inside a table."""
    return (
        isinstance(box, TextBox)
        and box.style["white-space-collapse"] in COLLAPSIBLE
        and not box.text.strip(" \t\r\n\f")
    )


def _is_table_ws_only_run(run: list[Box]) -> bool:
    """Whether a run inside a table/row-group/row has only collapsible whitespace."""
    return all(_is_irrelevant_table_ws(b) for b in run)


def _propagate_table_child_flags(target: Box, children: list[Box]) -> None:
    """Propagate out-of-flow and stacking flags from table children."""
    for c in children:
        if c.is_float or (c.has_float and not _always_bfc(c)):
            target.has_float = True
        if c.is_float or (
            c.has_paint_float and not (isinstance(c, BlockBox) and c.is_inline_block)
        ):
            target.has_paint_float = True
        if c.is_abs_pos or c.has_abs_pos:
            target.has_abs_pos = True
        if c.has_stacking:
            target.has_stacking = True


def _finalize_table_column(col: BlockBox) -> None:
    """Discard any children of a ``table-column`` box (CSS 2.2 §17.2)."""
    col.children = []
    col.has_float = False
    col.has_paint_float = False
    col.has_abs_pos = False


def _finalize_table_colgroup(cg: BlockBox) -> None:
    """Keep only ``table-column`` children inside a ``table-column-group``."""
    if not cg.children:
        return
    cg.children = [
        c for c in cg.children if isinstance(c, BlockBox) and c.table_role == "column"
    ]
    cg.has_float = False
    cg.has_paint_float = False
    cg.has_abs_pos = False


def _finalize_table_row(row: BlockBox) -> None:
    """Wrap misparented non-cell children of a row in anonymous ``table-cell``s."""
    children = row.children
    if not children:
        return
    needs_fixup = False
    for c in children:
        if not (c.is_abs_pos or (isinstance(c, BlockBox) and c.table_role == "cell")):
            needs_fixup = True
            break
    if not needs_fixup:
        return

    new_children: list[Box] = []
    run: list[Box] = []
    anon_style: Mapping[str, Any] | None = None

    def _flush_cell_run() -> None:
        nonlocal anon_style
        if not run:
            return
        if not _is_table_ws_only_run(run):
            if anon_style is None:
                anon_style = _AnonymousStyle(row.style)
            cell = BlockBox(
                None,
                anon_style,
                is_anonymous=True,
                table_role="cell",
                children=list(run),
            )
            _finalize_block_children(cell)
            _propagate_table_child_flags(cell, cell.children)
            new_children.append(cell)
        run.clear()

    for c in children:
        if c.is_abs_pos or (isinstance(c, BlockBox) and c.table_role == "cell"):
            _flush_cell_run()
            new_children.append(c)
        else:
            run.append(c)
    _flush_cell_run()
    row.children = new_children
    row.has_float = False
    row.has_paint_float = False
    row.has_abs_pos = False
    _propagate_table_child_flags(row, new_children)


def _finalize_table_row_group(rg: BlockBox) -> None:
    """Wrap misparented non-row children of a row group in anonymous ``table-row``s."""
    children = rg.children
    if not children:
        return
    needs_fixup = False
    for c in children:
        if not (c.is_abs_pos or (isinstance(c, BlockBox) and c.table_role == "row")):
            needs_fixup = True
            break
    if not needs_fixup:
        return

    new_children: list[Box] = []
    run: list[Box] = []
    anon_style: Mapping[str, Any] | None = None

    def _flush_row_run() -> None:
        nonlocal anon_style
        if not run:
            return
        if not _is_table_ws_only_run(run):
            if anon_style is None:
                anon_style = _AnonymousStyle(rg.style)
            row = BlockBox(
                None,
                anon_style,
                is_anonymous=True,
                table_role="row",
                children=list(run),
            )
            _finalize_table_row(row)
            new_children.append(row)
        run.clear()

    for c in children:
        if c.is_abs_pos or (isinstance(c, BlockBox) and c.table_role == "row"):
            _flush_row_run()
            new_children.append(c)
        else:
            run.append(c)
    _flush_row_run()
    rg.children = new_children
    rg.has_float = False
    rg.has_paint_float = False
    rg.has_abs_pos = False
    _propagate_table_child_flags(rg, new_children)


_TABLE_PROPER_CHILD_ROLES = frozenset(
    {
        "row-group",
        "header-group",
        "footer-group",
        "row",
        "column-group",
        "column",
    }
)


def _finalize_table_box(table_box: BlockBox) -> list[BlockBox]:
    """Fix up table children per CSS 2.2 §17.2.1 and return extracted captions."""
    children = table_box.children
    if not children:
        return []
    captions: list[BlockBox] = []
    new_children: list[Box] = []
    run: list[Box] = []
    anon_style: Mapping[str, Any] | None = None

    def _flush_table_run() -> None:
        nonlocal anon_style
        if not run:
            return
        if not _is_table_ws_only_run(run):
            if anon_style is None:
                anon_style = _AnonymousStyle(table_box.style)
            row = BlockBox(
                None,
                anon_style,
                is_anonymous=True,
                table_role="row",
                children=list(run),
            )
            _finalize_table_row(row)
            new_children.append(row)
        run.clear()

    for c in children:
        if isinstance(c, BlockBox) and c.table_role == "caption":
            _flush_table_run()
            captions.append(c)
        elif c.is_abs_pos or (
            isinstance(c, BlockBox) and c.table_role in _TABLE_PROPER_CHILD_ROLES
        ):
            _flush_table_run()
            new_children.append(c)
        else:
            run.append(c)
    _flush_table_run()

    table_box.children = new_children
    table_box.has_float = False
    table_box.has_paint_float = False
    table_box.has_abs_pos = False
    _propagate_table_child_flags(table_box, new_children)
    return captions


def _wrap_table_box(
    table_box: BlockBox,
    *,
    is_inline_table: bool,
    block_align: str | None = None,
) -> BlockBox:
    """Wrap ``table_box`` and its captions in a table wrapper box (CSS 2.2 §17.4)."""
    captions = _finalize_table_box(table_box)
    orig_style = table_box.style
    wrapper_style = _TableWrapperStyle(orig_style)
    inner_style = _TableInnerStyle(orig_style)

    wrapper = BlockBox(
        None,
        wrapper_style,
        is_anonymous=True,
        is_inline_block=is_inline_table,
        table_role="wrapper",
    )
    wrapper.is_float = table_box.is_float
    wrapper.is_abs_pos = table_box.is_abs_pos
    wrapper.is_flex_item = table_box.is_flex_item
    wrapper.is_grid_item = table_box.is_grid_item
    wrapper.abs_static_inline = table_box.abs_static_inline
    wrapper.block_align = block_align

    table_box.style = inner_style
    table_box.is_inline_block = False
    table_box.is_float = False
    table_box.is_abs_pos = False
    table_box.is_flex_item = False
    table_box.is_grid_item = False
    table_box.abs_static_inline = False
    table_box.block_align = None
    # Stacking/positioning properties moved to the wrapper.
    table_box.has_stacking = any(c.has_stacking for c in table_box.children)

    if captions:
        top_caps = [c for c in captions if c.style["caption-side"] != "bottom"]
        bot_caps = [c for c in captions if c.style["caption-side"] == "bottom"]
        wrapper.children = [*top_caps, table_box, *bot_caps]
    else:
        wrapper.children = [table_box]

    wrapper.has_float = False
    wrapper.has_paint_float = False
    wrapper.has_abs_pos = False
    wrapper.has_stacking = (
        wrapper.is_abs_pos
        or (
            (wrapper.is_flex_item or wrapper.is_grid_item)
            and orig_style["z-index"] != "auto"
        )
        or orig_style["position"] != "static"
        or _creates_stacking_context_style(orig_style)
    )
    _propagate_table_child_flags(wrapper, wrapper.children)
    return wrapper


def _wrap_misparented_table_children(
    children: list[Box], parent_style: Mapping[str, Any], *, is_inline: bool
) -> list[Box]:
    """Wrap contiguous runs of internal table boxes in an anonymous table."""
    has_internal = False
    for c in children:
        if isinstance(c, BlockBox) and c.table_role in _TABLE_INTERNAL_ROLES:
            has_internal = True
            break
    if not has_internal:
        return children

    new_children: list[Box] = []
    run: list[Box] = []
    ws_buf: list[Box] = []

    def _flush_table_run() -> None:
        if not run:
            if ws_buf:
                new_children.extend(ws_buf)
                ws_buf.clear()
            return
        anon_style = _AnonymousStyle(parent_style)
        anon_tbl = BlockBox(
            None,
            anon_style,
            is_anonymous=True,
            table_role="table",
            children=list(run),
        )
        new_children.append(_wrap_table_box(anon_tbl, is_inline_table=is_inline))
        run.clear()
        if ws_buf:
            new_children.extend(ws_buf)
            ws_buf.clear()

    for c in children:
        if isinstance(c, BlockBox) and c.table_role in _TABLE_INTERNAL_ROLES:
            if ws_buf:
                if run:
                    run.extend(ws_buf)
                else:
                    new_children.extend(ws_buf)
                ws_buf.clear()
            run.append(c)
        elif run and _is_irrelevant_table_ws(c):
            ws_buf.append(c)
        else:
            _flush_table_run()
            new_children.append(c)
    _flush_table_run()
    return new_children


def _finalize_block_children(block: BlockBox) -> None:
    """Wrap inline runs in anonymous ``BlockBox``es when ``block`` also has blocks."""
    children = block.children
    if not children:
        return
    if block.table_role is None or block.table_role in ("cell", "caption"):
        children = _wrap_misparented_table_children(
            children, block.style, is_inline=False
        )
        block.children = children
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
# The computed ``text-align`` values that also align block descendants (HTML
# 15.3.3): ``<center>`` and the ``align`` attributes give them.
_BLOCK_ALIGNS = {
    "-webkit-left": "left",
    "-webkit-center": "center",
    "-webkit-right": "right",
}


def _is_html_element(el: Any) -> bool:
    ns = getattr(el, "namespace_uri", _HTML_NAMESPACE)
    return ns is None or ns == _HTML_NAMESPACE


def _parse_html_table_spans(el: Any, role: str) -> tuple[int, int]:
    """Read HTML ``colspan``/``rowspan``/``span`` attributes, clamped per HTML spec."""
    if not _is_html_element(el):
        return 1, 1
    tag = el.local_name
    if role == "cell" and tag in ("td", "th"):
        raw_cs = el.get_attribute("colspan")
        cs = parse_non_negative_integer(raw_cs) if raw_cs is not None else None
        colspan = 1 if cs is None or cs == 0 else min(cs, 1000)
        raw_rs = el.get_attribute("rowspan")
        rs = parse_non_negative_integer(raw_rs) if raw_rs is not None else None
        rowspan = 1 if rs is None else min(rs, 65534)
        return colspan, rowspan
    if role in ("column", "column-group") and tag in ("col", "colgroup"):
        raw_sp = el.get_attribute("span")
        sp = parse_non_negative_integer(raw_sp) if raw_sp is not None else None
        span = 1 if sp is None or sp == 0 else min(sp, 1000)
        return span, 1
    return 1, 1


def _emit_element_replaced(
    parent_box: Box,
    node: Any,
    el_style: css.ComputedStyle,
    parent_style: css.ComputedStyle,
    resolver: css.StyleResolver,
    display: str,
    is_float: bool,
    is_abs_pos: bool,
    parent_is_flex: bool,
    parent_is_grid: bool,
    parent_is_fg: bool,
    style_stacking: bool,
    block_align: str | None,
    image: Image | None,
    gradient: Any,
    natural: NaturalSize,
    alt_text: str,
    *,
    svg: Any = None,
    svg_image: SvgImage | None = None,
) -> ReplacedBox:
    """Create a replaced box for an element (<img>, <svg> or single-image content) and adopt it."""
    if el_style["aspect-ratio"] != "auto":
        natural = _with_style_ratio(natural, el_style)
    replaced = ReplacedBox(
        node,
        el_style,
        image,
        natural=natural,
        alt=alt_text,
        gradient=gradient,
        is_block=(display in _BLOCK_DISPLAYS) or is_float or is_abs_pos or parent_is_fg,
        svg=svg,
        svg_image=svg_image,
    )
    replaced.is_float = is_float
    replaced.is_abs_pos = is_abs_pos
    replaced.is_flex_item = parent_is_flex and not is_abs_pos
    replaced.is_grid_item = parent_is_grid and not is_abs_pos
    replaced.has_stacking = style_stacking or (
        (replaced.is_flex_item or replaced.is_grid_item)
        and el_style["z-index"] != "auto"
    )
    if is_abs_pos:
        replaced.abs_static_inline = _pre_blockify_inline(resolver, node, parent_style)
    if (
        replaced.is_block
        and not is_float
        and not is_abs_pos
        and not replaced.is_flex_item
        and not replaced.is_grid_item
        and block_align is not None
    ):
        replaced.block_align = block_align
    _adopt(parent_box, replaced)
    return replaced


def _emit_element_alt(
    parent_box: Box,
    node: Any,
    el_style: css.ComputedStyle,
    parent_style: css.ComputedStyle,
    resolver: css.StyleResolver,
    display: str,
    is_float: bool,
    is_abs_pos: bool,
    parent_is_flex: bool,
    parent_is_grid: bool,
    parent_is_fg: bool,
    style_stacking: bool,
    alt_text: str,
    *,
    include_block: bool = False,
) -> None:
    """Create fallback ``[alt]`` text box for an unloaded replaced element."""
    alt_box_text = TextBox(node, el_style, f"[{alt_text}]")
    if (
        (include_block and display in _BLOCK_DISPLAYS)
        or is_float
        or is_abs_pos
        or (parent_is_fg and not is_abs_pos)
    ):
        alt_box = BlockBox(
            node,
            el_style,
            is_inline_block=(
                display in _INLINE_BLOCK_DISPLAYS
                and not is_float
                and not is_abs_pos
                and not parent_is_fg
            ),
        )
        alt_box.is_float = is_float
        alt_box.is_abs_pos = is_abs_pos
        alt_box.is_flex_item = parent_is_flex and not is_abs_pos
        alt_box.is_grid_item = parent_is_grid and not is_abs_pos
        alt_box.has_stacking = style_stacking or (
            (alt_box.is_flex_item or alt_box.is_grid_item)
            and el_style["z-index"] != "auto"
        )
        if is_abs_pos:
            alt_box.abs_static_inline = _pre_blockify_inline(
                resolver, node, parent_style
            )
        alt_box.children.append(alt_box_text)
        _adopt(parent_box, alt_box)
    else:
        parent_box.children.append(alt_box_text)


class _DeferredContainer:
    """Captured state for building a size container's subtree once sized."""

    __slots__ = (
        "ascii",
        "base_has_stacking",
        "box",
        "cells",
        "counters_snap",
        "el_style",
        "element",
        "image_loader",
        "image_types",
        "inside_marker",
        "is_fieldset",
        "is_flex",
        "is_grid",
        "parent_transparent",
        "quote_depth",
        "resolver",
        "svg_context",
        "url_image_loader",
    )

    def __init__(
        self,
        *,
        element: Any,
        box: BlockBox,
        el_style: Mapping[str, Any],
        resolver: css.StyleResolver,
        counters_snap: Any,
        quote_depth: int,
        base_has_stacking: bool,
        is_flex: bool,
        is_grid: bool,
        is_fieldset: bool,
        inside_marker: MarkerBox | None,
        parent_transparent: bool,
        image_loader: Callable[[str], Image | NaturalSize | None] | None,
        url_image_loader: Callable[[str, str | None], Image | NaturalSize | None]
        | None,
        image_types: frozenset[str],
        cells: bool,
        ascii: bool,
        svg_context: SvgContext | None = None,
    ) -> None:
        self.element = element
        self.box = box
        self.el_style = el_style
        self.resolver = resolver
        self.counters_snap = counters_snap
        self.quote_depth = quote_depth
        self.base_has_stacking = base_has_stacking
        self.is_flex = is_flex
        self.is_grid = is_grid
        self.is_fieldset = is_fieldset
        self.inside_marker = inside_marker
        self.parent_transparent = parent_transparent
        self.image_loader = image_loader
        self.url_image_loader = url_image_loader
        self.image_types = image_types
        self.cells = cells
        self.ascii = ascii
        self.svg_context = svg_context


def _make_url_loader(
    image_loader: Callable[[str], Image | NaturalSize | None] | None,
    url_image_loader: Callable[[str, str | None], Image | NaturalSize | None] | None,
) -> Callable[[str, str | None], Image | NaturalSize | None] | None:
    if url_image_loader is not None:
        return url_image_loader
    if image_loader is None:
        return None

    def _load_with_base(
        src: str, base: str | None = None
    ) -> Image | NaturalSize | None:
        return image_loader(resolve_url(src, base) if base else src)

    return _load_with_base


def _push_container_body(
    stack: list[Any],
    transparent: set[int],
    *,
    node: Any,
    box: Box,
    parent_box: Box | None,
    el_style: Mapping[str, Any],
    resolver: css.StyleResolver,
    quote_depth: list[int],
    counters: Counters,
    is_flex: bool,
    is_grid: bool,
    is_fieldset: bool,
    pops_frame: bool,
    adopt: bool,
    scope_qd: int | None,
    image_types: frozenset[str],
    load_url_image: Callable[[str, str | None], Image | NaturalSize | None] | None,
    cells: bool,
    work: _Work | None,
) -> None:
    """Resolve optional fieldset split, ``::before``, and push children onto ``stack``."""
    children = list(node.child_nodes)
    content_box = box
    legend = None
    if is_fieldset and isinstance(box, BlockBox):
        legend = _rendered_legend(node, resolver)
        if legend is not None:
            content_display = "flex" if is_flex else "grid" if is_grid else "flow-root"
            content_style = _fieldset_content_style(el_style, content_display)
            if box.fieldset is not None:
                box.fieldset.rendered = True
            box.style = _OverrideStyle(
                el_style,
                {
                    "display": "inline-block" if box.is_inline_block else "flow-root",
                    "overflow-x": "visible",
                    "overflow-y": "visible",
                },
            )
            box.is_flex = box.is_grid = False
            content_box = BlockBox(
                node, content_style, is_flex=is_flex, is_grid=is_grid
            )
            content_box.has_stacking = False
            children.remove(legend)

    before_box = _pseudo_box(
        node,
        resolver,
        "::before",
        quote_depth,
        counters,
        parent_style=el_style,
        parent_is_flex=is_flex,
        parent_is_grid=is_grid,
        image_types=image_types,
        load_fn=load_url_image,
        cells=cells,
        work=work,
    )
    if before_box is not None:
        if before_box.style["opacity"] == 0:
            transparent.add(id(before_box))
        _adopt(content_box, before_box)

    stack.append(("exit", node, box, parent_box, el_style, pops_frame, adopt, scope_qd))
    if content_box is not box:
        stack.append(("exit", node, content_box, box, el_style, False, True, None))
    # Flex and grid items are not moved themselves, but the blocks inside
    # them are.
    child_align = _BLOCK_ALIGNS.get(el_style["text-align"])
    for child in reversed(children):
        stack.append(("enter", child, content_box, el_style, child_align))
    if content_box is not box:
        stack.append(("enter", legend, box, el_style, None))


def _run_build_loop(
    stack: list[Any],
    transparent: set[int],
    *,
    dummy_parent: BlockBox | None,
    resolver: css.StyleResolver,
    counters: Counters,
    quote_depth: list[int],
    image_loader: Callable[[str], Image | NaturalSize | None] | None,
    url_image_loader: Callable[[str, str | None], Image | NaturalSize | None] | None,
    load_url_image: Callable[[str, str | None], Image | NaturalSize | None] | None,
    sources: ImageSources | None,
    image_types: frozenset[str],
    cells: bool,
    ascii: bool,
    work: _Work | None,
    deferred: dict[int, _DeferredContainer] | None,
    svg_context: SvgContext | None = None,
) -> None:
    """Shared iterative box builder used for full trees and deferred containers."""
    # The counter effects of a computed style (``None``: none), by ``id``.
    counter_cache: dict[int, Any] = {}
    # Per computed style: does it make a stacking context, has it a ``stretch``.
    stacking_style_cache: dict[int, tuple[bool, bool]] = {}

    while stack:
        frame = stack.pop()
        kind = frame[0]

        if kind == "exit":
            _, element, box, parent_box, el_style, pops_frame, adopt, scope_qd = frame
            target_parent = box if box is not None else parent_box
            assert target_parent is not None
            after_box = (
                None
                if isinstance(box, BlockBox)
                and box.fieldset is not None
                and box.fieldset.rendered
                # Its ``::after`` belongs to the content box.
                else _pseudo_box(
                    element,
                    resolver,
                    "::after",
                    quote_depth,
                    counters,
                    parent_style=el_style,
                    parent_is_flex=isinstance(target_parent, BlockBox)
                    and target_parent.is_flex,
                    parent_is_grid=isinstance(target_parent, BlockBox)
                    and target_parent.is_grid,
                    image_types=image_types,
                    load_fn=load_url_image,
                    cells=cells,
                    work=work,
                )
            )
            if after_box is not None:
                if after_box.style["opacity"] == 0:
                    transparent.add(id(after_box))
                _adopt(target_parent, after_box)

            if scope_qd is not None:
                counters.exit_scope()
                quote_depth[0] = scope_qd
            if pops_frame:
                counters.pop_frame()

            if isinstance(box, BlockBox):
                if box.is_flex or box.is_grid:
                    _finalize_flex_or_grid_children(box)
                elif box.table_role == "column":
                    _finalize_table_column(box)
                elif box.table_role == "column-group":
                    _finalize_table_colgroup(box)
                elif box.table_role == "row":
                    _finalize_table_row(box)
                elif box.table_role in ("row-group", "header-group", "footer-group"):
                    _finalize_table_row_group(box)
                elif box.table_role == "table":
                    is_inline_tbl = (
                        box.is_inline_block
                        and not box.is_float
                        and not box.is_abs_pos
                        and not (
                            isinstance(parent_box, BlockBox)
                            and (parent_box.is_flex or parent_box.is_grid)
                        )
                    )
                    b_align = box.block_align
                    box.block_align = None
                    box = _wrap_table_box(
                        box, is_inline_table=is_inline_tbl, block_align=b_align
                    )
                else:
                    _finalize_block_children(box)
                if adopt:
                    assert parent_box is not None
                    _adopt(parent_box, box)
            elif isinstance(box, InlineBox):
                if box.children:
                    box.children = _wrap_misparented_table_children(
                        box.children, box.style, is_inline=True
                    )
                assert parent_box is not None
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
                if transparent and id(node.parent) in transparent:
                    transparent.add(id(node))
                parent_box.children.append(TextBox(node, parent_style, node.data))
            continue

        if not hasattr(node, "local_name"):
            # Comment, ProcessingInstruction, etc.
            continue

        el_style = resolver.computed_style(node)
        if work is not None:
            work.advance()
        display = el_style["display"]
        if display == "none":
            continue
        if display in _WEBKIT_BOXES:
            el_style = _webkit_box_style(el_style)
            display = el_style["display"]

        # ``display: contents`` has no box for ``opacity`` to apply to.
        if (el_style["opacity"] == 0 and display != "contents") or (
            transparent and id(node.parent) in transparent
        ):
            transparent.add(id(node))

        sid = id(el_style)
        cached_flags = stacking_style_cache.get(sid)
        if cached_flags is None:
            cached_flags = stacking_style_cache[sid] = (
                el_style["position"] != "static"
                or _creates_stacking_context_style(el_style),
                _has_stretch(el_style),
            )
        style_stacking, has_stretch = cached_flags
        if has_stretch:
            el_style = _stretch_style(el_style, parent_style)

        if (
            not cells
            and svg_context is not None
            and isinstance(el_style["clip-path"], values.URL)
        ):
            cp_url = el_style["clip-path"]
            if cp_url.value.startswith("#") and len(cp_url.value) > 1:
                cid = cp_url.value[1:]
                if cid not in svg_context.clip_cache:

                    def _ensure_doc_ids() -> dict[str, Any]:
                        if svg_context.id_map is None:
                            svg_context.id_map = build_id_map(svg_context.root)
                        return svg_context.id_map

                    resolve_clip_path_refs(
                        cid,
                        _ensure_doc_ids,
                        resolver,
                        svg_context.clip_cache,
                        svg_context.use_budget,
                        svg_context.path_cache,
                        work=work,
                    )

        local_name = node.local_name
        if local_name == "picture" and sources is not None and _is_html_element(node):
            sources.enter_picture(node)
        control = forms.control_kind(node) if local_name in _CONTROL_ELEMENTS else None
        if control is not None and display == "contents":
            # ``display: contents`` computes to none on form controls.
            continue

        parent_is_flex = isinstance(parent_box, BlockBox) and parent_box.is_flex
        parent_is_grid = isinstance(parent_box, BlockBox) and parent_box.is_grid
        parent_is_fg = parent_is_flex or parent_is_grid

        if (
            display == "contents"
            and local_name == "svg"
            and getattr(node, "namespace_uri", None) == "http://www.w3.org/2000/svg"
        ):
            continue

        if display == "contents":
            children = list(node.child_nodes)
            # No box, so no counter effect, but the children's counters need a
            # frame.
            counters.frames.append(None)
            before_box = _pseudo_box(
                node,
                resolver,
                "::before",
                quote_depth,
                counters,
                parent_style=parent_style,
                parent_is_flex=parent_is_flex,
                parent_is_grid=parent_is_grid,
                image_types=image_types,
                load_fn=load_url_image,
                cells=cells,
                work=work,
            )
            if before_box is not None:
                if before_box.style["opacity"] == 0:
                    transparent.add(id(before_box))
                _adopt(parent_box, before_box)
            stack.append(("exit", node, None, parent_box, el_style, True, True, None))
            child_align = _BLOCK_ALIGNS.get(el_style["text-align"])
            for child in reversed(children):
                stack.append(("enter", child, parent_box, el_style, child_align))
            continue

        ops = counter_cache.get(sid, counter_cache)
        if ops is counter_cache:
            ops = counter_cache[sid] = counter_ops(
                el_style, display in _LIST_ITEM_DISPLAYS
            )
        counters.frames.append(None)
        if local_name in _LIST_CONTAINERS:
            ops = _with_list_reset(ops, node, local_name)
        if ops is not None:
            counters.apply(ops, node)

        is_style_contained = container_type_info(el_style)[0]
        saved_qd = quote_depth[0] if is_style_contained else None

        is_abs_pos = (
            el_style["position"] in ("absolute", "fixed")
            and parent_box is not dummy_parent
        )
        is_float = (
            not is_abs_pos
            and not parent_is_fg
            and el_style["float"] != "none"
            and parent_box is not dummy_parent
        )
        if (
            local_name == "svg"
            and getattr(node, "namespace_uri", None) == SVG_NAMESPACE
        ):
            if cells:
                name = svg_accessible_name(node)
                if name:
                    _emit_element_alt(
                        parent_box,
                        node,
                        el_style,
                        parent_style,
                        resolver,
                        display,
                        is_float,
                        is_abs_pos,
                        parent_is_flex,
                        parent_is_grid,
                        parent_is_fg,
                        style_stacking,
                        name,
                        include_block=True,
                    )
                    counters.pop_frame()
                    continue
            ratio = svg_viewbox_ratio(node.get_attribute("viewBox"))
            scene = (
                None
                if cells
                else build_svg_tree(
                    node,
                    resolver,
                    svg_style=el_style,
                    context=svg_context,
                    work=work,
                )
            )
            _emit_element_replaced(
                parent_box,
                node,
                el_style,
                parent_style,
                resolver,
                display,
                is_float,
                is_abs_pos,
                parent_is_flex,
                parent_is_grid,
                parent_is_fg,
                style_stacking,
                block_align,
                None,
                None,
                NaturalSize(None, None, ratio),
                "",
                svg=scene,
            )
            counters.pop_frame()
            continue

        if local_name == "br":
            if parent_is_fg and not is_abs_pos:
                br_box = BlockBox(
                    node,
                    el_style,
                    children=[LineBreakBox(node, el_style)],
                )
                br_box.is_flex_item = parent_is_flex
                br_box.is_grid_item = parent_is_grid
                br_box.has_stacking = style_stacking or (el_style["z-index"] != "auto")
                _adopt(parent_box, br_box)
            else:
                parent_box.children.append(LineBreakBox(node, el_style))
            counters.pop_frame()
            continue

        if local_name == "img" or control == "image":
            found = None
            density = 1.0
            if image_loader is not None:
                assert sources is not None
                if control == "image":
                    src = node.get_attribute("src")
                    source = None if src is None else (src, 1.0)
                else:
                    source = sources.select(node)
                if source is not None:
                    found = image_loader(source[0])
                    density = source[1]
            alt = node.get_attribute("alt")
            if found is None and not alt and el_style["aspect-ratio"] != "auto":
                # No image and no text, but a ratio (``width`` and ``height``
                # attributes): the box keeps its shape.
                missing_ratio = style_ratio(el_style)
                if missing_ratio is not None:
                    found = NaturalSize(None, None, missing_ratio)
            # In text mode an image's name says more than an empty area.
            if isinstance(found, NaturalSize) and cells and alt:
                found = None
            if found is not None:
                svg_img: SvgImage | None = None
                if isinstance(found, SvgImage):
                    image = None
                    svg_img = found
                    natural = apply_density(found.natural, density)
                elif isinstance(found, NaturalSize):
                    image = None
                    natural = apply_density(found, density)
                else:
                    image = found
                    natural = corrected_size(image.width, image.height, density)
                # An image still to arrive draws nothing, not its text.
                waiting = getattr(found, "uses", None)
                replaced = _emit_element_replaced(
                    parent_box,
                    node,
                    el_style,
                    parent_style,
                    resolver,
                    display,
                    is_float,
                    is_abs_pos,
                    parent_is_flex,
                    parent_is_grid,
                    parent_is_fg,
                    style_stacking,
                    block_align,
                    image,
                    None,
                    natural,
                    ""
                    if (image is not None or svg_img is not None or waiting is not None)
                    else alt or "",
                    svg_image=svg_img,
                )
                if waiting is not None:
                    waiting.append((replaced, density))
            elif alt:
                _emit_element_alt(
                    parent_box,
                    node,
                    el_style,
                    parent_style,
                    resolver,
                    display,
                    is_float,
                    is_abs_pos,
                    parent_is_flex,
                    parent_is_grid,
                    parent_is_fg,
                    style_stacking,
                    alt,
                )
            counters.pop_frame()
            continue

        if (
            control is None
            and (content_img := _single_content_image(el_style["content"])) is not None
        ):
            img_val, alt_items = content_img
            alt_text = ""
            if alt_items is not None:
                alt_text = (
                    _resolve_content_items(
                        alt_items, el_style["quotes"], quote_depth, counters
                    )
                    or ""
                )
            resolved_el = (
                None
                if (cells and load_url_image is None)
                else _resolve_css_image(img_val, resolver, image_types, load_url_image)
            )
            if resolved_el is not None:
                rkind, rpayload, rnatural = resolved_el
                if cells and rkind in ("svg", "gradient") and alt_text:
                    resolved_el = None
                else:
                    if rkind == "gradient":
                        _emit_element_replaced(
                            parent_box,
                            node,
                            el_style,
                            parent_style,
                            resolver,
                            display,
                            is_float,
                            is_abs_pos,
                            parent_is_flex,
                            parent_is_grid,
                            parent_is_fg,
                            style_stacking,
                            block_align,
                            None,
                            rpayload,
                            NaturalSize(None, None, None),
                            "",
                        )
                    elif rkind == "svg_image":
                        assert rnatural is not None
                        _emit_element_replaced(
                            parent_box,
                            node,
                            el_style,
                            parent_style,
                            resolver,
                            display,
                            is_float,
                            is_abs_pos,
                            parent_is_flex,
                            parent_is_grid,
                            parent_is_fg,
                            style_stacking,
                            block_align,
                            None,
                            None,
                            rnatural,
                            alt_text,
                            svg_image=rpayload,
                        )
                    elif rkind == "svg":
                        assert rnatural is not None
                        _emit_element_replaced(
                            parent_box,
                            node,
                            el_style,
                            parent_style,
                            resolver,
                            display,
                            is_float,
                            is_abs_pos,
                            parent_is_flex,
                            parent_is_grid,
                            parent_is_fg,
                            style_stacking,
                            block_align,
                            None,
                            None,
                            rnatural,
                            alt_text,
                        )
                    else:
                        assert rnatural is not None
                        _emit_element_replaced(
                            parent_box,
                            node,
                            el_style,
                            parent_style,
                            resolver,
                            display,
                            is_float,
                            is_abs_pos,
                            parent_is_flex,
                            parent_is_grid,
                            parent_is_fg,
                            style_stacking,
                            block_align,
                            rpayload,
                            None,
                            rnatural,
                            "",
                        )
                    counters.pop_frame()
                    continue
            if alt_text:
                _emit_element_alt(
                    parent_box,
                    node,
                    el_style,
                    parent_style,
                    resolver,
                    display,
                    is_float,
                    is_abs_pos,
                    parent_is_flex,
                    parent_is_grid,
                    parent_is_fg,
                    style_stacking,
                    alt_text,
                    include_block=True,
                )
            elif not (cells and load_url_image is None):
                missing_nat = (
                    NaturalSize(None, None, style_ratio(el_style))
                    if el_style["aspect-ratio"] != "auto"
                    else NaturalSize(0.0, 0.0, None)
                )
                _emit_element_replaced(
                    parent_box,
                    node,
                    el_style,
                    parent_style,
                    resolver,
                    display,
                    is_float,
                    is_abs_pos,
                    parent_is_flex,
                    parent_is_grid,
                    parent_is_fg,
                    style_stacking,
                    block_align,
                    None,
                    None,
                    missing_nat,
                    "",
                )
            counters.pop_frame()
            continue

        is_block = display in _BLOCK_DISPLAYS
        is_inline_block = display in _INLINE_BLOCK_DISPLAYS
        is_flex = display in _FLEX_DISPLAYS
        is_grid = display in _GRID_DISPLAYS
        raw_table_role = _TABLE_ROLE_MAP.get(display)
        if control is not None:
            is_block = display in _CONTROL_BLOCK_DISPLAYS
            is_inline_block = not is_block
            if control != "button-element":
                is_flex = is_grid = False
            if cells:
                el_style = _cell_control_style(el_style, control)
            raw_table_role = None
        # Only the rendered legend is ever a direct child of such a fieldset.
        is_legend = (
            isinstance(parent_box, BlockBox)
            and parent_box.fieldset is not None
            and parent_box.fieldset.rendered
        )
        is_fieldset = local_name == "fieldset" and _is_html_element(node)
        if is_legend:
            # Blockified, and never floated or positioned by definition.
            is_block, is_inline_block = True, False
            raw_table_role = None
        if is_fieldset:
            # ``flow-root`` for every display whose outer type is not inline.
            is_inline_block = display.startswith("inline") or display == "ruby"
            is_block = not is_inline_block
            raw_table_role = None
        if raw_table_role is not None and (
            raw_table_role == "table"
            or (not is_float and not is_abs_pos and not parent_is_fg)
        ):
            table_role: str | None = raw_table_role
            table_span, table_rowspan = _parse_html_table_spans(node, raw_table_role)
        else:
            table_role = None
            table_span, table_rowspan = 1, 1
        box: Box = (
            ControlBox(
                node,
                el_style,
                control,
                cells=cells,
                is_inline_block=(
                    is_inline_block
                    and not is_float
                    and not is_abs_pos
                    and not parent_is_fg
                ),
                is_flex=is_flex,
                is_grid=is_grid,
            )
            if control is not None
            else BlockBox(
                node,
                el_style,
                is_inline_block=(
                    is_inline_block
                    and not is_float
                    and not is_abs_pos
                    and not parent_is_fg
                ),
                is_flex=is_flex,
                is_grid=is_grid,
                table_role=table_role,
                table_span=table_span,
                table_rowspan=table_rowspan,
            )
            if (is_block or is_inline_block or is_float or is_abs_pos or parent_is_fg)
            else InlineBox(node, el_style)
        )
        box.is_float = is_float
        box.is_abs_pos = is_abs_pos
        box.is_flex_item = parent_is_flex and not is_abs_pos
        box.is_grid_item = parent_is_grid and not is_abs_pos
        base_stacking = style_stacking or (
            (box.is_flex_item or box.is_grid_item) and el_style["z-index"] != "auto"
        )
        box.has_stacking = base_stacking
        if is_abs_pos:
            box.abs_static_inline = _pre_blockify_inline(resolver, node, parent_style)
        if is_legend:
            assert isinstance(box, BlockBox)
            box.is_legend = True
            block_align = None
        if is_fieldset:
            assert isinstance(box, BlockBox)
            box.fieldset = FieldsetInfo(rendered=False, cells=cells)
        if (
            isinstance(box, BlockBox)
            and not box.is_inline_block
            and not is_float
            and not is_abs_pos
            and not box.is_flex_item
            and not box.is_grid_item
            and block_align is not None
        ):
            box.block_align = block_align

        inside_marker: MarkerBox | None = None

        if display in ("list-item", "flow-root list-item") and isinstance(
            box, BlockBox
        ):
            idx = counters.value("list-item")
            marker_style = resolver.computed_style(node, "::marker")
            marker_content = marker_style["content"]
            list_style_type = marker_style["list-style-type"]
            fallback_text = _generated_marker_text(list_style_type, idx, ascii)
            is_outside = marker_style["list-style-position"] != "inside"
            if isinstance(marker_content, values.ContentWithAlt):
                mc_items = marker_content.items
                mc_alt = marker_content.alt
            else:
                mc_items = marker_content
                mc_alt = None

            marker_box: MarkerBox | None = None
            if isinstance(mc_items, tuple):
                resolved_mc, saw_mc_img, _ = _build_content_sequence(
                    mc_items,
                    mc_alt,
                    node,
                    marker_style,
                    quote_depth,
                    counters,
                    resolver,
                    image_types,
                    load_url_image,
                    cells=cells,
                    is_content_item=True,
                    work=work,
                )
                text_parts = [it for it in resolved_mc if isinstance(it, str)]
                has_rep = any(isinstance(it, ReplacedBox) for it in resolved_mc)
                if cells:
                    m_text = "".join(text_parts) or (
                        fallback_text if saw_mc_img else ""
                    )
                    if m_text:
                        marker_box = MarkerBox(
                            node,
                            marker_style,
                            m_text,
                            is_outside=is_outside,
                            list_style_type=list_style_type,
                            custom_content=True,
                        )
                elif has_rep:
                    marker_box = MarkerBox(
                        node,
                        marker_style,
                        "".join(text_parts),
                        is_outside=is_outside,
                        list_style_type=list_style_type,
                        custom_content=True,
                        items=tuple(resolved_mc),
                    )
                elif text_parts:
                    marker_box = MarkerBox(
                        node,
                        marker_style,
                        "".join(text_parts),
                        is_outside=is_outside,
                        list_style_type=list_style_type,
                        custom_content=True,
                    )
            elif marker_content == "normal":
                lsi = marker_style["list-style-image"]
                resolved_lsi = (
                    _resolve_css_image(lsi, resolver, image_types, load_url_image)
                    if lsi != "none"
                    else None
                )
                if resolved_lsi is not None and not cells:
                    lkind, lpayload, lnatural = resolved_lsi
                    m_child_style = _OverrideStyle(
                        marker_style, _CONTENT_IMAGE_OVERRIDES
                    )
                    if lkind == "gradient":
                        lrep = ReplacedBox(
                            node,
                            m_child_style,
                            None,
                            gradient=lpayload,
                            natural=NaturalSize(None, None, None),
                        )
                    elif lkind == "svg_image":
                        assert lnatural is not None
                        lrep = ReplacedBox(
                            node,
                            m_child_style,
                            None,
                            natural=lnatural,
                            svg_image=lpayload,
                        )
                    elif lkind == "svg":
                        assert lnatural is not None
                        lrep = ReplacedBox(node, m_child_style, None, natural=lnatural)
                    else:
                        assert lnatural is not None
                        lrep = ReplacedBox(
                            node, m_child_style, lpayload, natural=lnatural
                        )
                    marker_box = MarkerBox(
                        node,
                        marker_style,
                        fallback_text,
                        is_outside=is_outside,
                        list_style_type=list_style_type,
                        custom_content=False,
                        items=(lrep,),
                        gap=7.0,
                        is_list_style_image=True,
                    )
                elif fallback_text:
                    marker_box = MarkerBox(
                        node,
                        marker_style,
                        fallback_text,
                        is_outside=is_outside,
                        list_style_type=list_style_type,
                        custom_content=False,
                    )

            if marker_box is not None:
                if is_outside:
                    box.marker = marker_box
                else:
                    inside_marker = marker_box
                    box.children.append(marker_box)

        if control is not None and control != "button-element":
            _fill_control(box, resolver)
            _adopt(parent_box, box)
            counters.pop_frame()
            if saved_qd is not None:
                quote_depth[0] = saved_qd
            continue

        if (
            deferred is not None
            and isinstance(box, BlockBox)
            and any(container_size_axes(box))
        ):
            counters.enter_scope()
            snap = counters.snapshot()
            counters.exit_scope()
            counters.pop_frame()
            subtree_qd = quote_depth[0]
            assert saved_qd is not None
            quote_depth[0] = saved_qd
            deferred[id(box)] = _DeferredContainer(
                element=node,
                box=box,
                el_style=el_style,
                resolver=resolver,
                counters_snap=snap,
                quote_depth=subtree_qd,
                base_has_stacking=base_stacking,
                is_flex=is_flex,
                is_grid=is_grid,
                is_fieldset=is_fieldset,
                inside_marker=inside_marker,
                parent_transparent=id(node) in transparent,
                image_loader=image_loader,
                url_image_loader=url_image_loader,
                image_types=image_types,
                cells=cells,
                ascii=ascii,
                svg_context=svg_context,
            )
            _adopt(parent_box, box)
            continue

        if is_style_contained:
            counters.enter_scope()
        _push_container_body(
            stack,
            transparent,
            node=node,
            box=box,
            parent_box=parent_box,
            el_style=el_style,
            resolver=resolver,
            quote_depth=quote_depth,
            counters=counters,
            is_flex=is_flex,
            is_grid=is_grid,
            is_fieldset=is_fieldset,
            pops_frame=True,
            adopt=True,
            scope_qd=saved_qd,
            image_types=image_types,
            load_url_image=load_url_image,
            cells=cells,
            work=work,
        )


def _used_dark(style: Mapping[str, Any], resolver: css.StyleResolver) -> bool:
    """Whether ``style``'s used color scheme is dark."""
    return used_scheme_is_dark(
        style["color-scheme"], resolver.media.prefers_color_scheme == "dark"
    )


def build_box_tree(
    document: Any,
    resolver: css.StyleResolver,
    *,
    image_loader: Callable[[str], Image | NaturalSize | None] | None = None,
    url_image_loader: Callable[[str, str | None], Image | NaturalSize | None]
    | None = None,
    image_types: frozenset[str] = BUILTIN_MIME_TYPES,
    cells: bool = False,
    ascii: bool = False,
    work: _Work | None = None,
    deferred: dict[int, _DeferredContainer] | None = None,
) -> BlockBox:
    """Build the layout box tree for ``document`` using ``resolver``.

    ``image_loader`` is given the one URL an ``<img>`` chooses from ``src``,
    ``srcset`` and ``<picture>``, for the viewport and resolution of
    ``resolver.media``; it returns the image, or only the natural size of one
    that cannot be drawn. ``image_types`` are the MIME types a ``<source>``
    may name. ``cells`` builds form controls for a character grid and
    ``ascii`` writes counters and markers in ASCII. ``work`` counts the
    elements as their styles are computed. ``deferred``, when supplied, receives
    eligible query containers so layout can populate ``resolver`` sizes before
    building their subtrees.
    """
    doc_el = document.document_element
    if doc_el is None:
        return BlockBox(None, _FALLBACK_STYLE_DICT, is_anonymous=True)

    root_style = resolver.computed_style(doc_el)
    if root_style["display"] == "none":
        hidden = BlockBox(doc_el, root_style)
        hidden.dark = _used_dark(root_style, resolver)
        return hidden

    dummy_parent = BlockBox(None, root_style, is_anonymous=True)
    load_url_image = _make_url_loader(image_loader, url_image_loader)
    sources = (
        None if image_loader is None else ImageSources(resolver.media, image_types)
    )
    quote_depth = [0]
    counters = Counters(ascii=ascii)
    stack: list[Any] = [("enter", doc_el, dummy_parent, root_style, None)]
    transparent: set[int] = set()
    svg_context = SvgContext(doc_el)

    _run_build_loop(
        stack,
        transparent,
        dummy_parent=dummy_parent,
        resolver=resolver,
        counters=counters,
        quote_depth=quote_depth,
        image_loader=image_loader,
        url_image_loader=url_image_loader,
        load_url_image=load_url_image,
        sources=sources,
        image_types=image_types,
        cells=cells,
        ascii=ascii,
        work=work,
        deferred=deferred,
        svg_context=svg_context,
    )

    if dummy_parent.children and isinstance(dummy_parent.children[0], BlockBox):
        root = dummy_parent.children[0]
    else:
        root = BlockBox(doc_el, root_style, children=dummy_parent.children)
    if svg_context.clip_cache:
        root.clip_paths = svg_context.clip_cache
    if transparent:
        _hide_transparent(root, transparent)
    root.dark = _used_dark(root_style, resolver)
    return root


def build_container_subtree(
    info: _DeferredContainer,
    *,
    work: _Work | None = None,
    deferred: dict[int, _DeferredContainer] | None = None,
) -> None:
    """Build (or rebuild) the deferred subtree of a sized container ``info``."""
    resolver = info.resolver
    load_url_image = _make_url_loader(info.image_loader, info.url_image_loader)
    sources = (
        None
        if info.image_loader is None
        else ImageSources(resolver.media, info.image_types)
    )
    node = info.element
    if (
        sources is not None
        and getattr(node, "local_name", None) == "picture"
        and _is_html_element(node)
    ):
        sources.enter_picture(node)
    counters = Counters.from_snapshot(info.counters_snap)
    quote_depth = [info.quote_depth]
    transparent: set[int] = set()
    stack: list[Any] = []
    _push_container_body(
        stack,
        transparent,
        node=node,
        box=info.box,
        parent_box=None,
        el_style=info.el_style,
        resolver=resolver,
        quote_depth=quote_depth,
        counters=counters,
        is_flex=info.is_flex,
        is_grid=info.is_grid,
        is_fieldset=info.is_fieldset,
        pops_frame=False,
        adopt=False,
        scope_qd=None,
        image_types=info.image_types,
        load_url_image=load_url_image,
        cells=info.cells,
        work=work,
    )
    _run_build_loop(
        stack,
        transparent,
        dummy_parent=None,
        resolver=resolver,
        counters=counters,
        quote_depth=quote_depth,
        image_loader=info.image_loader,
        url_image_loader=info.url_image_loader,
        load_url_image=load_url_image,
        sources=sources,
        image_types=info.image_types,
        cells=info.cells,
        ascii=info.ascii,
        work=work,
        deferred=deferred,
        svg_context=info.svg_context,
    )
    if transparent or info.parent_transparent:
        _hide_transparent(info.box, transparent, root_hidden=info.parent_transparent)


def sync_tree_flags(root: Box) -> None:
    """Iteratively recompute ancestor paint/abspos/stacking flags after deferred builds."""
    stack: list[tuple[str, Box]] = [("enter", root)]
    while stack:
        kind, box = stack.pop()
        if kind == "enter":
            children = getattr(box, "children", ())
            if not children:
                continue
            stack.append(("exit", box))
            for child in children:
                if getattr(child, "children", None):
                    stack.append(("enter", child))
            continue

        for child in box.children:
            if child.is_float or (
                child.has_paint_float
                and not (child.is_flex_item or child.is_grid_item)
                and not (isinstance(child, BlockBox) and child.is_inline_block)
            ):
                box.has_paint_float = True
            if child.is_abs_pos or child.has_abs_pos:
                box.has_abs_pos = True
            if child.has_stacking or (
                (child.is_flex_item or child.is_grid_item)
                and child.style["z-index"] != "auto"
            ):
                box.has_stacking = True


def _hide_transparent(
    root: Box, transparent: set[int], *, root_hidden: bool = False
) -> None:
    """Stop painting the boxes under ``opacity: 0``.

    Such a box is laid out as before and is painted like a ``visibility:
    hidden`` one, which no descendant can undo. ``transparent`` holds the
    ``id`` of DOM nodes and of pseudo-element boxes. Other opacities are still
    painted opaque (group opacity is a later step).
    """
    stack: list[tuple[Any, bool]] = [(root, root_hidden)]
    while stack:
        box, hidden = stack.pop()
        node = box.element
        hidden = (
            hidden
            or id(box) in transparent
            or (node is not None and id(node) in transparent)
        )
        # ``collapse`` changes table layout and paints nothing either way.
        if hidden and box.style["visibility"] == "visible":
            box.style = _OverrideStyle(box.style, _HIDDEN)
        marker = getattr(box, "marker", None)
        if marker is not None:
            stack.append((marker, hidden))
        stack.extend((child, hidden) for child in getattr(box, "children", ()))
