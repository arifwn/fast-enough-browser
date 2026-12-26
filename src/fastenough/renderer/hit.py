"""Hit testing, element rectangles, find in page and the overlays drawn on top.

:class:`HitIndex` is built from a painting pass that records what each box and
text fragment covers, between the same clips and transforms and in the same
stacking order as it was painted (:mod:`fastenough.renderer.paint`), so there
is no second implementation of CSS 2.2 Appendix E to keep in step. ``Page``
builds one with :meth:`~fastenough.renderer.page.Page.hit_index`.

The rules: a box or fragment is found by its border box (rounded corners are
ignored); ``visibility: hidden`` is not found, ``opacity: 0`` is;
``pointer-events: none`` is skipped; an ``overflow`` clip (and the clips of a
positioned box's containing blocks) limits what is found, ``clip-path`` does
not; a transformed box is found where it is drawn. The topmost, last painted,
match wins.

Text positions count Python code points of the DOM text node's data.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from fastenough import dom

from ._marks import Mark
from .boxes import BlockBox, Box, InlineBox, TextBox
from .display_list import (
    DisplayCommand,
    DisplayList,
    DrawBorder,
    FillRect,
    PopClip,
    PopTransform,
    PushClip,
    PushTransform,
)
from .fonts.metrics import TextMeasurer
from .geometry import Edges, Rect
from .layout.text import spacing_width, text_spacing
from .vector import Transform

__all__ = [
    "HitIndex",
    "HitResult",
    "TextMatch",
    "overlay_commands",
]

_HTML = "http://www.w3.org/1999/xhtml"
_FOCUS = (0, 95, 204, 255)
_MATCH = (255, 225, 0, 100)
_CURRENT = (255, 140, 0, 150)


@dataclass(frozen=True, slots=True)
class HitResult:
    """What is under a point.

    ``element`` is the topmost element, ``text`` the DOM text node and
    ``offset`` the position in its data when the point is on text, and
    ``link`` the nearest ``a`` or ``area`` with an ``href`` at or above
    ``element``.
    """

    element: Any
    text: Any = None
    offset: int | None = None
    link: Any = None


@dataclass(frozen=True, slots=True)
class TextMatch:
    """One occurrence of a searched string: where it is drawn, and the element
    that holds its first character."""

    rects: tuple[Rect, ...]
    element: Any


def _invert(matrix: Transform) -> Transform | None:
    a, b, c, d, e, f = matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f
    det = a * d - b * c
    if det == 0.0 or not math.isfinite(det):
        return None
    return Transform(
        d / det,
        -b / det,
        -c / det,
        a / det,
        (c * f - d * e) / det,
        (b * e - a * f) / det,
    )


def _bounds(matrix: Transform | None, rect: Rect) -> Rect:
    """The axis-aligned box around ``rect`` drawn through ``matrix``."""
    if matrix is None:
        return rect
    points = [
        matrix.apply(x, y) for x in (rect.x, rect.right) for y in (rect.y, rect.bottom)
    ]
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    return Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _intersect(a: Rect, b: Rect) -> Rect | None:
    x0, y0 = max(a.x, b.x), max(a.y, b.y)
    x1, y1 = min(a.right, b.right), min(a.bottom, b.bottom)
    return Rect(x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


class _Entry:
    __slots__ = ("box", "clips", "fragment", "inverse", "matrix", "rect")

    def __init__(
        self,
        mark: Mark,
        matrix: Transform | None,
        inverse: Transform | None,
        clips: tuple[tuple[Rect, Transform | None, Transform | None], ...],
    ) -> None:
        self.box = mark.box
        self.rect = mark.rect
        self.fragment = mark.fragment
        self.matrix = matrix
        self.inverse = inverse
        self.clips = clips

    def contains(self, x: float, y: float) -> tuple[float, float] | None:
        """The point in the entry's own coordinates if it is on the entry."""
        for rect, inverse, _ in self.clips:
            cx, cy = (x, y) if inverse is None else inverse.apply(x, y)
            if not (rect.x <= cx < rect.right and rect.y <= cy < rect.bottom):
                return None
        if self.inverse is not None:
            x, y = self.inverse.apply(x, y)
        rect = self.rect
        if rect.x <= x < rect.right and rect.y <= y < rect.bottom:
            return x, y
        return None

    def page_rect(self, rect: Rect) -> Rect | None:
        """``rect`` (in the entry's coordinates) as drawn, clipped."""
        result: Rect | None = _bounds(self.matrix, rect)
        for clip, _, matrix in self.clips:
            if result is None:
                return None
            result = _intersect(result, _bounds(matrix, clip))
        return result


def _entries(commands: DisplayList) -> list[_Entry]:
    entries: list[_Entry] = []
    # (matrix, inverse) stack, and (clip rect, inverse, matrix) stack.
    transforms: list[tuple[Transform | None, Transform | None]] = [(None, None)]
    clips: tuple[tuple[Rect, Transform | None, Transform | None], ...] = ()
    saved: list[tuple[tuple[Rect, Transform | None, Transform | None], ...]] = []
    for command in commands:
        kind = command.__class__
        if kind is Mark:
            matrix, inverse = transforms[-1]
            entries.append(_Entry(command, matrix, inverse, clips))  # type: ignore[arg-type]
        elif kind is PushClip:
            matrix, inverse = transforms[-1]
            saved.append(clips)
            clips = (*clips, (command.rect, inverse, matrix))  # type: ignore[union-attr]
        elif kind is PopClip:
            clips = saved.pop()
        elif kind is PushTransform:
            outer = transforms[-1][0]
            matrix = command.matrix  # type: ignore[union-attr]
            matrix = matrix if outer is None else outer @ matrix
            inverse = _invert(matrix)
            transforms.append((matrix, inverse))
        elif kind is PopTransform:
            transforms.pop()
    return entries


def _is_link(element: Any) -> bool:
    return (
        getattr(element, "local_name", None) in ("a", "area")
        and getattr(element, "namespace_uri", _HTML) == _HTML
        and element.get_attribute("href") is not None
    )


def _element_of(box: Box) -> Any:
    element = box.element
    if isinstance(element, dom.Text):
        return element.parent_element
    return element


def _link_of(element: Any) -> Any:
    while element is not None:
        if _is_link(element):
            return element
        element = element.parent_element
    return None


def _block_runs(root: BlockBox) -> Iterator[list[Any]]:
    """The line fragments of each block, in document order.

    Fragments of one block make one run of text; an ``inline-block`` in a line
    is a run of its own, visited where it stands.
    """
    stack: list[Any] = [root]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            yield item
            continue
        if isinstance(item, InlineBox):
            # Its inline-blocks were visited with the lines.
            stack.extend(
                reversed(
                    [
                        c
                        for c in item.children
                        if isinstance(c, InlineBox)
                        or (isinstance(c, BlockBox) and not c.is_inline_block)
                    ]
                )
            )
            continue
        if not isinstance(item, BlockBox):
            continue
        order: list[Any] = []
        run: list[Any] = []
        for line in item.lines:
            for fragment in line.fragments:
                inner = fragment.box
                if isinstance(inner, BlockBox) and inner.is_inline_block:
                    if run:
                        order.append(run)
                        run = []
                    order.append(inner)
                else:
                    run.append((line, fragment))
        if run:
            order.append(run)
        order += [
            child
            for child in item.children
            if (isinstance(child, BlockBox) and not child.is_inline_block)
            or (isinstance(child, InlineBox) and (child.has_float or child.has_abs_pos))
        ]
        stack.extend(reversed(order))


def _align(
    data: str, text: str, start: int, breaks: bool = False
) -> tuple[list[int], int]:
    """For each character of ``text`` (a laid-out piece of ``data``), its offset.

    Layout collapses white space, drops soft hyphens and zero-width characters
    and may change case. Only those are skipped: any other character of
    ``text`` consumes one character of ``data``, so a changed one (``ß`` shown
    as ``SS``) cannot throw off the rest. With ``breaks`` a new line in
    ``data`` is a forced break, so it is never a space of ``text``.
    """
    offsets = []
    position = start
    size = len(data)
    pending = ""  # the rest of a character that upper casing made longer
    for char in text:
        if pending and char == pending[0]:
            pending = pending[1:]
            offsets.append(offsets[-1])
            continue
        space = char in " \t\n\f\r"
        while position < size:
            candidate = data[position]
            if candidate.lower() == char.lower() or (
                space and candidate in (" \t\f\r" if breaks else " \t\n\f\r")
            ):
                break
            if candidate not in " \t\n\f\r\xad\u200b":
                break
            position += 1
        offsets.append(min(position, size))
        upper = data[position : position + 1].upper()
        pending = upper[1:] if len(upper) > 1 and upper[0] == char else ""
        position += 1
    return offsets, position


def _fold(text: str) -> str:
    """Lower case, one character for one."""
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text)


class HitIndex:
    """The painted boxes and text of one layout of a page."""

    __slots__ = ("_by_fragment", "_entries", "_measurer", "_offsets", "_root")

    def __init__(
        self, root: BlockBox, commands: DisplayList, measurer: TextMeasurer
    ) -> None:
        self._root = root
        self._measurer = measurer
        self._entries = _entries(commands)
        self._by_fragment = {
            id(entry.fragment): entry
            for entry in self._entries
            if entry.fragment is not None
        }
        self._offsets: dict[int, list[int]] | None = None

    def _fragment_offsets(self) -> dict[int, list[int]]:
        """For each text fragment, the DOM offset of each of its characters."""
        if self._offsets is None:
            offsets: dict[int, list[int]] = {}
            positions: dict[int, int] = {}
            for run in _block_runs(self._root):
                for _, fragment in run:
                    box = fragment.box
                    node = box.element
                    if isinstance(box, TextBox) and isinstance(node, dom.Text):
                        offsets[id(fragment)], positions[id(box)] = _align(
                            node.data,
                            fragment.text,
                            positions.get(id(box), 0),
                            fragment.style.get("white-space-collapse")
                            in ("preserve", "preserve-breaks", "break-spaces"),
                        )
            self._offsets = offsets
        return self._offsets

    def _advance(self, fragment: Any, end: int) -> float:
        """The width of the first ``end`` characters of ``fragment``."""
        text = fragment.text[:end]
        width = self._measurer.measure_width(text, fragment.style)
        letter = text_spacing(fragment.style, self._measurer)[0]
        return width + (spacing_width(text, letter, 0.0) if letter else 0.0)

    def _offset_at(self, fragment: Any, x: float) -> int | None:
        offsets = self._fragment_offsets().get(id(fragment))
        if not offsets:
            return None
        local = x - fragment.rect.x
        low, high = 0, len(fragment.text)
        while low < high:  # the last character starting at or before x
            middle = (low + high + 1) // 2
            if self._advance(fragment, middle) <= local:
                low = middle
            else:
                high = middle - 1
        if low == len(offsets):
            return offsets[-1] + 1
        return offsets[low]

    def hit_test(self, x: float, y: float) -> HitResult | None:
        """The topmost element under ``(x, y)``, in page CSS pixels."""
        for entry in reversed(self._entries):
            box, fragment = entry.box, entry.fragment
            style: Mapping[str, Any] = box.style if fragment is None else fragment.style
            if style.get("pointer-events") == "none":
                continue
            point = entry.contains(x, y)
            if point is None:
                continue
            element = _element_of(box)
            if element is None:
                continue
            text = offset = None
            if fragment is not None and isinstance(box.element, dom.Text):
                text = box.element
                offset = self._offset_at(fragment, point[0])
            return HitResult(element, text, offset, _link_of(element))
        return None

    def elements(self) -> set[int]:
        """The ``id`` of every element drawn, and of its ancestors."""
        found: set[int] = set()
        for entry in self._entries:
            element = _element_of(entry.box)
            while element is not None and id(element) not in found:
                found.add(id(element))
                element = element.parent_element
        return found

    def rects_of(self, element: Any) -> list[Rect]:
        """The border boxes ``element`` is drawn as, one per line for an inline."""
        rects = []
        for entry in self._entries:
            if entry.fragment is None and entry.box.element is element:
                rect = entry.page_rect(entry.rect)
                if rect is not None:
                    rects.append(rect)
        if rects:
            return rects
        # No box of its own (``display: contents``): what its content covers.
        for entry in self._entries:
            node = _element_of(entry.box)
            while node is not None and node is not element:
                node = node.parent_element
            if node is element:
                rect = entry.page_rect(entry.rect)
                if rect is not None:
                    rects.append(rect)
        return rects

    def _search_runs(self) -> Iterator[tuple[str, list[tuple[Any, int] | None]]]:
        """Each block's visible text, and the (fragment, index) of each character."""
        offsets = self._fragment_offsets()
        for run in _block_runs(self._root):
            chars: list[str] = []
            sources: list[tuple[Any, int] | None] = []
            previous = None  # (line, node, offset) of the last character
            for line, fragment in run:
                found = offsets.get(id(fragment))
                if not found or id(fragment) not in self._by_fragment:
                    continue
                node = fragment.box.element
                if previous is not None and previous[0] is not line:
                    last_node, last = previous[1], previous[2]
                    gap = (
                        node.data[last + 1 : found[0]]
                        if node is last_node
                        else last_node.data[last + 1 :] + node.data[: found[0]]
                    )
                    if any(c in " \t\n\f\r" for c in gap) and chars[-1] != " ":
                        chars.append(" ")
                        sources.append(None)
                for index, char in enumerate(fragment.text):
                    if char in " \t\n\f\r\xa0":
                        if chars and chars[-1] == " ":
                            continue
                        char = " "
                    elif char == "\xad":
                        continue
                    chars.append(char)
                    sources.append((fragment, index))
                previous = (line, node, found[-1])
            if chars:
                yield _fold("".join(chars)), sources

    def find(self, query: str) -> list[TextMatch]:
        """Every occurrence of ``query``, ignoring case, in document order.

        Text is searched as laid out, across inline boxes and line breaks
        within one block, with white space collapsed to one space. Generated
        content, form controls and hidden text are not searched.
        """
        wanted = _fold(" ".join(query.split()))
        if not wanted:
            return []
        if query[:1].isspace():
            wanted = " " + wanted
        if query[-1:].isspace():
            wanted += " "
        matches = []
        for text, sources in self._search_runs():
            start = text.find(wanted)
            while start >= 0:
                match = self._match(sources[start : start + len(wanted)])
                if match is not None:
                    matches.append(match)
                start = text.find(wanted, start + len(wanted))
        return matches

    def _match(self, sources: list[tuple[Any, int] | None]) -> TextMatch | None:
        spans: dict[int, list[Any]] = {}
        for source in sources:
            if source is not None:
                fragment, index = source
                span = spans.setdefault(id(fragment), [fragment, index, index])
                span[2] = index
        rects = []
        element = None
        for key, (fragment, first, last) in spans.items():
            entry = self._by_fragment[key]
            left = self._advance(fragment, first)
            right = self._advance(fragment, last + 1)
            box = fragment.rect
            rect = entry.page_rect(Rect(box.x + left, box.y, right - left, box.height))
            if rect is not None:
                rects.append(rect)
                if element is None:
                    element = _element_of(fragment.box)
        return TextMatch(tuple(rects), element) if rects else None


def overlay_commands(
    focus: Sequence[Rect] = (),
    matches: Sequence[Rect] = (),
    current: Sequence[Rect] = (),
) -> list[DisplayCommand]:
    """The commands drawn after a page's own: find highlights and a focus ring.

    ``matches`` are tinted yellow, ``current`` (the selected match) orange, and
    each ``focus`` rectangle gets a two pixel ring just outside it.
    """
    commands: list[DisplayCommand] = [FillRect(rect, _MATCH) for rect in matches]
    commands += [FillRect(rect, _CURRENT) for rect in current]
    for rect in focus:
        ring = Rect(rect.x - 2.0, rect.y - 2.0, rect.width + 4.0, rect.height + 4.0)
        commands.append(
            DrawBorder(
                ring,
                Edges(2.0, 2.0, 2.0, 2.0),
                (_FOCUS,) * 4,  # type: ignore[arg-type]
                ("solid",) * 4,  # type: ignore[arg-type]
            )
        )
    return commands
