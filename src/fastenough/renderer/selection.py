"""The text of a laid-out page as something that can be selected (ADR 0047).

A :class:`TextMap` is built over a :class:`~fastenough.renderer.hit.HitIndex`.
It answers which boundary between characters is nearest to a point, what word
or paragraph stands there, what text a range holds and where it is drawn.

A *position* is ``(text node, offset)``. Offsets count the code points of the
node's data, and positions are compared in document order, whatever order
layout put the text in.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from fastenough import dom
from fastenough.utils.words import word_at

from .display_list import (
    DisplayCommand,
    DisplayList,
    DrawLine,
    DrawText,
    FillRect,
    PopClip,
    PopTransform,
    PushClip,
    PushTransform,
    color_to_rgba,
)
from .geometry import Rect
from .hit import HitIndex, _block_runs

__all__ = ["Position", "TextMap"]

_Color = tuple[int, int, int, int]
# Chrome 158's highlight on Linux, measured 2026-12-26.
_HIGHLIGHT: _Color = (51, 103, 209, 255)
_HIGHLIGHT_TEXT: _Color = (255, 255, 255, 255)

Position = tuple[Any, int]

_PRESERVE = frozenset({"preserve", "preserve-breaks", "break-spaces"})
_INLINE = frozenset({"contents", "none", "ruby", "ruby-text"})
# Their content is the control's own, not the page's text.
_CONTROLS = frozenset({"input", "select", "textarea"})
_SPACE = " \t\n\f\r"


class _Piece:
    """One painted fragment of one text node."""

    __slots__ = ("entry", "fragment", "node", "offsets", "ordinal", "rect")

    def __init__(
        self, node: Any, ordinal: int, fragment: Any, offsets: list[int], entry: Any
    ) -> None:
        self.node = node
        self.ordinal = ordinal
        self.fragment = fragment
        self.offsets = offsets
        self.entry = entry
        self.rect: Rect | None = None  # where it is drawn, once asked

    @property
    def start(self) -> tuple[int, int]:
        return self.ordinal, self.offsets[0]

    @property
    def end(self) -> tuple[int, int]:
        return self.ordinal, self.offsets[-1] + 1


class TextMap:
    """The selectable text of ``index``.

    ``style_of`` is ``StyleResolver.computed_style``: the style of an element,
    or of its pseudo-element given as a second argument.
    """

    def __init__(
        self,
        index: HitIndex,
        document: Any,
        style_of: Callable[..., Mapping[str, Any]],
    ) -> None:
        self._index = index
        self._style_of = style_of
        self._ordinals: dict[int, int] = {}
        # Text nodes and ``br`` elements in document order, held so that the
        # ids above stay theirs.
        self._nodes: list[Any] = []
        self._breaks: list[int] = []
        stack = [document]
        while stack:
            node = stack.pop()
            if isinstance(node, dom.Text):
                self._ordinals[id(node)] = len(self._nodes)
                self._nodes.append(node)
                continue
            if getattr(node, "local_name", None) == "br":
                self._breaks.append(len(self._nodes))
                self._nodes.append(node)
                continue
            stack.extend(reversed(getattr(node, "child_nodes", ())))
        self._selectable: dict[int, bool] = {}
        self._displays: dict[int, str] = {}
        offsets = index._fragment_offsets()
        pieces = []
        for run in _block_runs(index._root):
            for _, fragment in run:
                found = offsets.get(id(fragment))
                entry = index._by_fragment.get(id(fragment))
                if not found or entry is None:
                    continue
                node = fragment.box.element
                ordinal = self._ordinals.get(id(node))
                if ordinal is None or not self._may_select(node.parent_element):
                    continue
                pieces.append(_Piece(node, ordinal, fragment, found, entry))
        pieces.sort(key=lambda p: (p.ordinal, p.offsets[0]))
        self._pieces = pieces
        self._starts = [p.start for p in pieces]
        # For points: the drawn pieces by their top edge, and for colours the
        # text of the last display list by its baseline.
        self._by_top: list[tuple[float, int]] | None = None
        self._tallest = 0.0
        self._lines: tuple[Any, list[float], list[tuple[int, Any]]] | None = None

    def __bool__(self) -> bool:
        return bool(self._pieces)

    def at_scroll(self, index: HitIndex) -> TextMap:
        """This text where ``index`` (a :meth:`HitIndex.at` of the one the map
        was built on) has it."""
        if index is self._index:
            return self
        view = object.__new__(TextMap)
        view.__dict__.update(self.__dict__)
        view._index = index
        view._pieces = [
            _Piece(
                p.node,
                p.ordinal,
                p.fragment,
                p.offsets,
                index._by_fragment[id(p.fragment)],
            )
            for p in self._pieces
        ]
        view._by_top, view._tallest, view._lines = None, 0.0, None
        return view

    # The document

    def _may_select(self, element: Any) -> bool:
        """``user-select`` as it is used: ``auto`` follows the parent."""
        chain = []
        allowed = True
        while element is not None:
            known = self._selectable.get(id(element))
            if known is not None:
                allowed = known
                break
            if element.local_name in _CONTROLS:
                chain.append(element)
                allowed = False
                break
            value = self._style_of(element)["user-select"]
            chain.append(element)
            if value != "auto":
                allowed = value != "none"
                break
            element = element.parent_element
        for item in chain:
            self._selectable[id(item)] = allowed
        return allowed

    def _display(self, element: Any) -> str:
        found = self._displays.get(id(element))
        if found is None:
            found = self._displays[id(element)] = str(
                self._style_of(element)["display"]
            )
        return found

    def _ancestor(self, node: Any, wanted: Callable[[str], bool]) -> Any:
        element = node.parent_element
        while element is not None and not wanted(self._display(element)):
            element = element.parent_element
        return element

    def key(self, position: Position) -> tuple[int, int] | None:
        """Where ``position`` is in document order, or ``None`` if its node
        left the document."""
        node, offset = position
        ordinal = self._ordinals.get(id(node))
        return None if ordinal is None else (ordinal, offset)

    # Points

    def _place(self, piece: _Piece) -> Rect | None:
        if piece.rect is None:
            found = piece.entry.page_rect(piece.fragment.rect)
            piece.rect = Rect(0.0, -math.inf, 0.0, 0.0) if found is None else found
        return None if piece.rect.y == -math.inf else piece.rect

    def _top_edges(self) -> list[tuple[float, int]]:
        """``(top edge, number)`` of the drawn pieces, from the top down."""
        by_top = self._by_top
        if by_top is None:
            by_top = []
            for number, piece in enumerate(self._pieces):
                rect = self._place(piece)
                if rect is not None:
                    by_top.append((rect.y, number))
                    self._tallest = max(self._tallest, rect.height)
            by_top.sort()
            self._by_top = by_top
        return by_top

    def _nearest(self, x: float, y: float) -> tuple[int, float] | None:
        """The piece nearest to the point (vertically first) and how far above
        or below it the point is."""
        by_top = self._top_edges()
        best = -1
        nearest = (math.inf, math.inf)
        middle = bisect_right(by_top, (y, len(self._pieces)))
        # Downwards until a top is farther than the best, then upwards until
        # not even the tallest piece could reach.
        for step, index in ((1, middle), (-1, middle - 1)):
            while 0 <= index < len(by_top):
                top, number = by_top[index]
                if (top - y if step > 0 else y - top - self._tallest) > nearest[0]:
                    break
                index += step
                rect = self._pieces[number].rect
                assert rect is not None
                dy = max(rect.y - y, y - rect.bottom, 0.0)
                if dy > nearest[0]:
                    continue
                found = (dy, max(rect.x - x, x - rect.right, 0.0))
                # Of two at the same distance, the later one.
                if found < nearest or (found == nearest and number > best):
                    best, nearest = number, found
        return None if best < 0 else (best, nearest[0])

    def at(self, x: float, y: float) -> tuple[int, Position, int] | None:
        """What is nearest to the point: the piece, the boundary between
        characters, and the offset of the character there (for words)."""
        found = self._nearest(x, y)
        if found is None:
            return None
        best, away = found
        rect = self._pieces[best].rect
        assert rect is not None
        if away >= rect.height / 2.0:  # well above or below every line
            # The far end of the line, whatever is under the point.
            x = 1e12 if y > rect.y else -1e12
            found = self._nearest(x, y)
            assert found is not None
            best = found[0]
        piece = self._pieces[best]
        rect = piece.rect
        assert rect is not None
        length = len(piece.fragment.text)
        px = x
        if piece.entry.inverse is not None:
            px, _ = piece.entry.inverse.apply(x, y)
        local = px - piece.fragment.rect.x
        if abs(x) >= 1e12:
            local = x
        advance = self._index._advance
        low, high = 0, length
        while low < high:  # the last character starting at or before the point
            middle = (low + high + 1) // 2
            if advance(piece.fragment, middle) <= local:
                low = middle
            else:
                high = middle - 1
        under = min(low, length - 1)
        boundary = low
        if low < length:
            left = advance(piece.fragment, low)
            if local - left > (advance(piece.fragment, low + 1) - left) / 2.0:
                boundary += 1
        offsets = piece.offsets
        offset = offsets[boundary] if boundary < len(offsets) else offsets[-1] + 1
        character = offsets[min(under, len(offsets) - 1)]
        return best, (piece.node, offset), character

    # Text

    def _separator(self, a: _Piece, b: _Piece) -> str:
        """What stands between the text of two neighbouring pieces."""
        if a.node is b.node:
            gap = a.node.data[a.offsets[-1] + 1 : b.offsets[0]]
            if (
                "\n" in gap
                and a.fragment.style.get("white-space-collapse") in _PRESERVE
            ):
                return "\n" * gap.count("\n")
            return " " if any(c in _SPACE for c in gap) else ""
        breaks = bisect_left(self._breaks, b.ordinal) - bisect_right(
            self._breaks, a.ordinal
        )

        def is_block(display: str) -> bool:
            return not display.startswith("inline") and display not in _INLINE

        before = self._ancestor(a.node, is_block)
        after = self._ancestor(b.node, is_block)
        if before is not after:

            def is_cell(display: str) -> bool:
                return display == "table-cell"

            cell_a = self._ancestor(a.node, is_cell)
            cell_b = self._ancestor(b.node, is_cell)
            if (
                cell_a is not None
                and cell_b is not None
                and cell_a is not cell_b
                and cell_a.parent_element is cell_b.parent_element
            ):
                return "\t"
            breaks = max(breaks, 1)
            element = a.node.parent_element
            while element is not None:
                if element.local_name == "p" and not _holds(element, b.node):
                    return "\n" * max(breaks, 2)
                element = element.parent_element
        if breaks:
            return "\n" * breaks
        tail = a.node.data[a.offsets[-1] + 1 :]
        if "\n" in tail and a.fragment.style.get("white-space-collapse") in _PRESERVE:
            return "\n" * tail.count("\n")
        parts = [tail, b.node.data[: b.offsets[0]]]
        parts += [
            node.data
            for node in self._nodes[a.ordinal + 1 : b.ordinal]
            if isinstance(node, dom.Text)
            and node.parent_element is not None
            and self._display(node.parent_element) != "none"
        ]
        return " " if any(c in _SPACE for part in parts for c in part) else ""

    def _characters(
        self, start: tuple[int, int], end: tuple[int, int]
    ) -> tuple[list[str], list[tuple[Any, int, int]]]:
        """The text between two keys and, for each character, the node it came
        from with the offsets before and after it."""
        chars: list[str] = []
        sources: list[tuple[Any, int, int]] = []
        if not start < end:
            return chars, sources
        first = max(0, bisect_right(self._starts, start) - 1)
        previous = None
        for piece in self._pieces[first:]:
            if previous is not None and previous.end >= start:
                if piece.start > end:
                    break
                separator = self._separator(previous, piece)
                if separator == " " and (
                    (chars and chars[-1] in " \t\n")
                    or piece.fragment.text[:1] in (" ", "\t")
                ):
                    separator = ""
                elif separator.startswith(("\n", "\t")):
                    while chars and chars[-1] == " " and not _preserved(previous):
                        chars.pop()
                        sources.pop()
                for char in separator:
                    chars.append(char)
                    sources.append((previous.node, previous.end[1], previous.end[1]))
            previous = piece
            if piece.end <= start:
                continue
            if piece.start >= end:
                break
            data = piece.node.data
            tab = -1
            for char, offset in zip(piece.fragment.text, piece.offsets, strict=False):
                if not start <= (piece.ordinal, offset) < end:
                    continue
                if char == " " and data[offset : offset + 1] == "\t":
                    if offset == tab:
                        continue
                    tab, char = offset, "\t"
                chars.append(char)
                sources.append((piece.node, offset, offset + 1))
        return chars, sources

    def text(self, start: Position, end: Position) -> str:
        """The text from ``start`` to ``end``, as Chrome's
        ``Selection.toString()`` gives it: block boundaries and ``br`` as new
        lines, table cells apart by tabs, white space collapsed as shown."""
        a, b = self.key(start), self.key(end)
        if a is None or b is None:
            return ""
        return "".join(self._characters(a, b)[0])

    # Units

    def _paragraph(self, number: int) -> tuple[int, int]:
        """The first and last piece of the block line group around one."""
        pieces = self._pieces
        first = last = number
        while first > 0:
            if set("\n\t") & set(self._separator(pieces[first - 1], pieces[first])):
                break
            first -= 1
        while last + 1 < len(pieces):
            if set("\n\t") & set(self._separator(pieces[last], pieces[last + 1])):
                break
            last += 1
        return first, last

    def word(self, number: int, character: int) -> tuple[Position, Position]:
        """The word holding the character at offset ``character`` of the
        piece ``number``."""
        first, last = self._paragraph(number)
        pieces = self._pieces
        chars, sources = self._characters(pieces[first].start, pieces[last].end)
        node = pieces[number].node
        at = next(
            (
                i
                for i, (n, offset, _) in enumerate(sources)
                if n is node and offset >= character
            ),
            len(chars) - 1,
        )
        start, end = word_at("".join(chars), at)
        if start >= end:
            position = (node, character)
            return position, position
        return (
            (sources[start][0], sources[start][1]),
            (sources[end - 1][0], sources[end - 1][2]),
        )

    def paragraph(self, number: int) -> tuple[Position, Position]:
        """What a triple click takes: the lines of one block between forced
        breaks, with the new lines that end it."""
        first, last = self._paragraph(number)
        pieces = self._pieces
        start = pieces[first]
        end = pieces[last]
        stop = (end.node, end.end[1])
        if last + 1 < len(pieces):
            following = pieces[last + 1]
            if "\t" not in self._separator(end, following):
                stop = (following.node, following.offsets[0])
        return (start.node, start.offsets[0]), stop

    def everything(self) -> tuple[Position, Position] | None:
        if not self._pieces:
            return None
        first, last = self._pieces[0], self._pieces[-1]
        return (first.node, first.offsets[0]), (last.node, last.end[1])

    # Where a range is drawn

    def colors(self, element: Any) -> tuple[_Color, _Color | None]:
        """The background and text colour of a selection in ``element``.

        An authored ``::selection`` colour or background replaces both of the
        default highlight colours, as in Chrome.
        """
        style = self._style_of(element, "::selection")
        own = color_to_rgba(self._style_of(element)["color"])
        background = color_to_rgba(style["background-color"])
        color = color_to_rgba(style["color"])
        if background is None and color == own:
            return _HIGHLIGHT, _HIGHLIGHT_TEXT
        return background or (0, 0, 0, 0), color

    def _text_lines(
        self, commands: DisplayList
    ) -> tuple[list[float], list[tuple[int, Any]]]:
        """The text and line commands of ``commands`` outside transforms, by
        the height of their start, with their places in painting order."""
        cached = self._lines
        if cached is None or cached[0] is not commands:
            found: list[tuple[float, int, Any]] = []
            transforms = 0
            for number, command in enumerate(commands):
                kind = command.__class__
                if kind is PushTransform:
                    transforms += 1
                elif kind is PopTransform:
                    transforms -= 1
                elif (kind is DrawText or kind is DrawLine) and not transforms:
                    start = command.origin if kind is DrawText else command.start
                    found.append((start.y, number, command))
            found.sort(key=lambda item: item[:2])
            cached = self._lines = (
                commands,
                [item[0] for item in found],
                [item[1:] for item in found],
            )
        return cached[1], cached[2]

    def overlay(
        self, rects: list[tuple[Rect, Any, float | None]], commands: DisplayList
    ) -> list[DisplayCommand]:
        """What draws the selection of ``rects`` (as :meth:`rects` gives them)
        over the page's own ``commands``.

        The background goes over what was painted, so the text is drawn again
        on it: only the text on the baselines of the selected text, or else
        text that something else covers would show in the highlight. A rect
        without a baseline takes all its text. Where it cannot be drawn again,
        as under a transform, the background is see-through instead.
        """
        if not rects:
            return []
        heights, lines = self._text_lines(commands)
        result: list[DisplayCommand] = []
        merged: list[tuple[Rect, _Color, _Color | None, set[float | None]]] = []
        for rect, element, baseline in rects:
            background, color = self.colors(element)
            if merged:
                last, last_background, last_color, baselines = merged[-1]
                if (
                    (rect.y, rect.height) == (last.y, last.height)
                    and -0.5 <= rect.x - last.right <= 0.5
                    and (background, color) == (last_background, last_color)
                ):
                    merged[-1] = (
                        Rect(last.x, last.y, rect.right - last.x, last.height),
                        background,
                        color,
                        baselines,
                    )
                    baselines.add(baseline)
                    continue
            merged.append((rect, background, color, {baseline}))
        for rect, background, color, baselines in merged:
            found = []
            for index in range(
                bisect_left(heights, rect.y), bisect_right(heights, rect.bottom)
            ):
                number, command = lines[index]
                if command.__class__ is DrawText:
                    start = command.origin
                    if None not in baselines and not any(
                        abs(start.y - y) < 0.01 for y in baselines if y is not None
                    ):
                        continue
                else:
                    start = command.start
                if start.x < rect.right:
                    found.append((number, command))
            if not found:
                background = (*background[:3], min(background[3], 110))
            if background[3]:
                result.append(FillRect(rect, background))
            if not found:
                continue
            result.append(PushClip(rect))
            for _, command in sorted(found, key=lambda item: item[0]):
                if color is not None:
                    command = replace(command, color=color)
                result.append(replace(command, shadows=()))
            result.append(PopClip())
        return result

    def rects(
        self, start: Position, end: Position, view: Rect
    ) -> list[tuple[Rect, Any, float]]:
        """The rectangles of page coordinates that show the range, in ``view``
        only, each with the element whose text it covers and that text's
        baseline."""
        a, b = self.key(start), self.key(end)
        if a is None or b is None or not a < b:
            return []
        found = []
        advance = self._index._advance
        by_top = self._top_edges()
        low = bisect_left(by_top, (view.y - self._tallest, -1))
        high = bisect_left(by_top, (view.bottom, -1))
        for number in sorted(number for _, number in by_top[low:high]):
            piece = self._pieces[number]
            if piece.start >= b or piece.end <= a:
                continue
            rect = piece.rect
            assert rect is not None
            if not (
                rect.bottom > view.y and rect.x < view.right and rect.right > view.x
            ):
                continue
            if piece.start < a or piece.end > b:
                offsets = piece.offsets
                i = bisect_left(offsets, a[1]) if piece.ordinal == a[0] else 0
                j = (
                    bisect_left(offsets, b[1])
                    if piece.ordinal == b[0]
                    else len(offsets)
                )
                if j <= i:
                    continue
                box = piece.fragment.rect
                left = advance(piece.fragment, i)
                width = advance(piece.fragment, j) - left
                rect = piece.entry.page_rect(
                    Rect(box.x + left, box.y, width, box.height)
                )
                if rect is None:
                    continue
            if rect.width > 0 and rect.height > 0:
                found.append(
                    (
                        rect,
                        piece.node.parent_element,
                        piece.fragment.baseline + piece.entry.shift[1],
                    )
                )
        return found


def _preserved(piece: _Piece) -> bool:
    return piece.fragment.style.get("white-space-collapse") in _PRESERVE


def _holds(element: Any, node: Any) -> bool:
    while node is not None:
        if node is element:
            return True
        node = node.parent_element
    return False
