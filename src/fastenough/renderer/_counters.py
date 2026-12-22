"""CSS counters (CSS Lists 3 section 4), kept while the box tree is built.

``build_box_tree`` walks the document in tree order, so a counter is a stack
per name: ``counter-reset`` pushes (or, when the innermost counter of that name
was made by the element or one of its earlier siblings, replaces it),
``counter-increment`` and ``counter-set`` change the innermost one and create
it first when there is none. A counter is in scope from the element that made
it to the end of that element's parent, which is the frame it belongs to; a
frame is opened for every element and closed after its ``::after``. Nothing
here recurses, and ``counters()`` costs its nesting depth.

Values are 32-bit integers; an increment that would pass the limit leaves the
value as it was (what Chrome does), and a set or reset value is clamped.
"""

from __future__ import annotations

from typing import Any

from ._counter_styles import format_counter

__all__ = ["Counters", "counter_ops"]

_MAX = 2**31 - 1
_MIN = -(2**31)


def _clamp(value: int) -> int:
    return _MAX if value > _MAX else max(value, _MIN)


class Counter:
    """One counter: its value, its step (-1 when reversed), the depth of the
    frame that holds it, and whether it is nested in one of the same name."""

    __slots__ = ("depth", "nested", "step", "value", "weak")

    def __init__(
        self, value: int, step: int, depth: int, nested: bool, weak: bool = False
    ) -> None:
        self.value = value
        self.step = step
        self.depth = depth
        self.nested = nested
        # Made by looking a counter up (``counter()`` of a name nobody made).
        self.weak = weak


def counter_ops(style: Any, is_list_item: bool) -> tuple[Any, Any, Any] | None:
    """The reset, increment and set lists of ``style``, or ``None`` when it
    has no counter effect.

    A list item that does not mention ``list-item`` in ``counter-increment``
    increments it implicitly (CSS Lists 3 section 4.6; the increment is
    ``None`` and means the counter's own step).
    """
    reset = style["counter-reset"]
    increment = style["counter-increment"]
    set_ = style["counter-set"]
    has_reset = reset != "none"
    has_inc = increment != "none"
    has_set = set_ != "none"
    if is_list_item and (
        not has_inc or all(name != "list-item" for name, _ in increment)
    ):
        implicit = (("list-item", None),)
        increment = implicit if not has_inc else (*increment, *implicit)
        has_inc = True
    if not (has_reset or has_inc or has_set):
        return None
    return (
        reset if has_reset else (),
        increment if has_inc else (),
        set_ if has_set else (),
    )


class Counters:
    """The counters in scope at the point of the walk."""

    __slots__ = ("ascii", "by_name", "frames", "scopes")

    def __init__(self, *, ascii: bool = False) -> None:
        self.ascii = ascii
        self.by_name: dict[str, list[Counter]] = {}
        # The names each open frame made, ``None`` while it made none.
        self.frames: list[list[str] | None] = [None]
        # Stack of frame indices separating style-contained subtrees.
        self.scopes: list[int] = []

    def enter_scope(self) -> None:
        """Open a CSS Contain 2 style-containment subtree scope."""
        self.frames.append(None)
        self.scopes.append(len(self.frames) - 1)

    def exit_scope(self) -> None:
        """Close the innermost style-containment subtree scope."""
        self.scopes.pop()
        self.pop_frame()

    def snapshot(self) -> tuple[bool, dict[str, list[tuple[int, int, bool, bool]]]]:
        """Capture read-only ancestor counters for a deferred container subtree."""
        if not self.by_name:
            return (self.ascii, {})
        snap = {
            name: [(c.value, c.step, c.nested, c.weak) for c in stack]
            for name, stack in self.by_name.items()
        }
        return (self.ascii, snap)

    @classmethod
    def from_snapshot(
        cls, snap: tuple[bool, dict[str, list[tuple[int, int, bool, bool]]]]
    ) -> Counters:
        """Reconstruct a scoped ``Counters`` state from ``snapshot()``."""
        ascii_, items = snap
        inst = cls(ascii=ascii_)
        # Put all inherited ancestor counters at depth 0 behind a scope barrier
        # at depth 1 so reading sees them, mutations nest inside frame 1, and
        # no outer depth ever needs to be materialized.
        inst.frames.append(None)
        inst.scopes.append(1)
        if items:
            by_name = inst.by_name
            for name, entries in items.items():
                by_name[name] = [
                    Counter(value, step, 0, nested, weak)
                    for value, step, nested, weak in entries
                ]
        return inst

    def pop_frame(self) -> None:
        """Close the innermost frame: its counters go out of scope."""
        names = self.frames.pop()
        if names:
            by_name = self.by_name
            for name in reversed(names):
                stack = by_name[name]
                stack.pop()
                if not stack:
                    del by_name[name]

    def _instantiate(
        self,
        name: str,
        value: int,
        step: int,
        weak: bool = False,
        *,
        implicit: bool = False,
    ) -> Counter:
        """Make a counter on the element whose frame is the innermost one.

        A counter lives in the frame of the element's parent, so it reaches
        the element, its later siblings and their descendants, and a reset by
        a later sibling replaces it. Chrome (and CSS 2.1's nested ``ol``
        example) differ from the literal text of CSS Lists 3 in one case,
        which is followed here: a reset that finds a counter of the same name
        already in scope makes a nested counter that lives only in the
        element's own frame, so the element's later siblings do not see it.
        """
        frames = self.frames
        own = len(frames) - 1
        parent = own - 1
        barrier = self.scopes[-1] if self.scopes else 0
        by_name = self.by_name
        stack = by_name.get(name)
        if stack is None:
            depth = parent if parent >= barrier else own
            counter = Counter(value, step, depth, False, weak)
            by_name[name] = [counter]
        else:
            top = stack[-1]
            if top.depth < barrier:
                replace = False
            elif top.weak:
                # Chrome: a reset replaces a counter that only a lookup made.
                replace = not weak
            elif top.nested:
                replace = top.depth == own  # made by this element
            else:
                replace = top.depth == parent  # made by a sibling or this element
            if replace:
                counter = Counter(value, step, top.depth, top.nested, weak)
                stack[-1] = counter
                return counter
            depth = (
                parent
                if (implicit and top.depth < barrier and parent >= barrier)
                else own
            )
            counter = Counter(value, step, depth, True, weak)
            stack.append(counter)
        names = frames[depth]
        if names is None:
            frames[depth] = [name]
        else:
            names.append(name)
        return counter

    def _innermost(self, name: str, weak: bool = False) -> Counter:
        stack = self.by_name.get(name)
        if stack:
            barrier = self.scopes[-1] if self.scopes else 0
            if weak or stack[-1].depth >= barrier:
                return stack[-1]
        return self._instantiate(name, 0, 1, weak, implicit=True)

    def apply(self, ops: tuple[Any, Any, Any], node: Any) -> None:
        """Run an element's (or pseudo-element's) reset, increment and set.

        The caller has opened the element's frame, the innermost one.
        """
        reset, increment, set_ = ops
        for name, value, is_reversed in reset:
            if value is None:
                value = _reversed_start(node) if name == "list-item" else 0
            self._instantiate(name, _clamp(value), -1 if is_reversed else 1)
        for name, amount in increment:
            counter = self._innermost(name)
            new = counter.value + (counter.step if amount is None else amount)
            if _MIN <= new <= _MAX:
                counter.value = new
        for name, value in set_:
            self._innermost(name).value = _clamp(value)

    def value(self, name: str) -> int:
        """The innermost counter's value; a counter that does not exist is
        created, at 0, in the current frame."""
        return self._innermost(name, True).value

    def text(self, name: str, style: str) -> str:
        """``counter(name, style)``."""
        return format_counter(
            self._innermost(name, True).value, style, ascii=self.ascii
        )

    def texts(self, name: str, separator: str, style: str) -> str:
        """``counters(name, separator, style)``, outermost counter first."""
        stack = self.by_name.get(name)
        if not stack:
            return format_counter(
                self._innermost(name, True).value, style, ascii=self.ascii
            )
        ascii_ = self.ascii
        return separator.join(
            format_counter(c.value, style, ascii=ascii_) for c in stack
        )


def _reversed_start(node: Any) -> int:
    """A reversed ``list-item`` counter without a value starts one above the
    number of list items that are children of the element."""
    count = 0
    for child in node.child_nodes:
        if getattr(child, "local_name", None) == "li":
            count += 1
    return count + 1
