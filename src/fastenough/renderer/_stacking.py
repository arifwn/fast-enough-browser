"""Shared CSS 2.2 Appendix E stacking context tree for both painters."""

from __future__ import annotations

from ._masking import has_mask
from ._transforms import has_transform
from .boxes import BlockBox, Box, InlineBox, ReplacedBox
from .layout.position import ClipRect

__all__ = [
    "StackingContext",
    "build_stacking_tree",
    "can_transform",
    "creates_stacking_context",
    "is_stacking_participant",
    "is_transformed",
]


def creates_stacking_context(box: Box, *, is_root: bool = False) -> bool:
    """Whether ``box`` establishes a CSS stacking context."""
    if is_root:
        return True
    if not isinstance(box, (BlockBox, InlineBox, ReplacedBox)):
        return False
    style = box.style
    if (box.is_flex_item or box.is_grid_item) and style["z-index"] != "auto":
        return True
    pos = style["position"]
    if pos in ("fixed", "sticky"):
        return True
    if pos in ("absolute", "relative") and style["z-index"] != "auto":
        return True
    return (
        style["opacity"] < 1.0
        or (has_transform(style) and can_transform(box))
        or style["isolation"] == "isolate"
        or style["mix-blend-mode"] != "normal"
        or style["filter"] != "none"
        or style["clip-path"] != "none"
        or has_mask(style)
    )


def can_transform(box: Box) -> bool:
    """Whether a transform applies to ``box``: not to a non-replaced inline
    box, a column or a column group."""
    return not isinstance(box, InlineBox) and not (
        isinstance(box, BlockBox) and box.table_role in ("column", "column-group")
    )


def is_transformed(box: Box) -> bool:
    """Whether ``box`` is drawn through a transform of its own."""
    return (
        isinstance(box, (BlockBox, ReplacedBox))
        and has_transform(box.style)
        and can_transform(box)
    )


def is_stacking_participant(box: Box) -> bool:
    """Whether ``box`` is painted as a positioned/stacking entry in Appendix E."""
    if not isinstance(box, (BlockBox, InlineBox, ReplacedBox)):
        return False
    return box.style["position"] != "static" or creates_stacking_context(box)


class StackingContext:
    """One node in the Appendix E painting tree."""

    __slots__ = (
        "box",
        "escapes",
        "inline_owners",
        "is_real_sc",
        "neg_children",
        "owner_block",
        "paint_clip",
        "pos_children",
        "table_of",
        "z_index",
        "zero_children",
    )

    def __init__(
        self,
        box: Box,
        z_index: int,
        paint_clip: ClipRect | None,
        *,
        is_real_sc: bool,
        owner_block: BlockBox | None = None,
    ) -> None:
        self.box = box
        #: Whether an absolutely positioned descendant is not clipped by
        #: ``paint_clip``, so the clip cannot go around the whole context.
        self.escapes = False
        self.z_index = z_index
        self.paint_clip = paint_clip
        self.is_real_sc = is_real_sc
        self.owner_block = owner_block
        self.inline_owners: dict[int, InlineBox] | None = None
        self.neg_children: list[StackingContext] = []
        self.zero_children: list[StackingContext] = []
        self.pos_children: list[StackingContext] = []
        #: ``id`` of each table cell, row and row group inside a table with
        #: stacking descendants, to that table box (the root context's only).
        self.table_of: dict[int, BlockBox] | None = None


def build_stacking_tree(root: BlockBox) -> StackingContext:
    """Build the Appendix E stacking context tree iteratively from ``root``."""
    root_sc = StackingContext(root, 0, root.paint_clip, is_real_sc=True)
    # Stack entries: (box, enclosing_real_sc, owner_block, inline_owner)
    stack: list[tuple[Box, StackingContext, BlockBox, InlineBox | None]] = [
        (child, root_sc, root, None) for child in reversed(root.children)
    ]
    all_real_scs: list[StackingContext] = [root_sc]
    inline_owners: dict[int, InlineBox] = {}
    table_of: dict[int, BlockBox] = {}
    clipped = False

    while stack:
        box, parent_sc, owner_block, inline_owner = stack.pop()
        if not isinstance(box, (BlockBox, InlineBox, ReplacedBox)):
            continue

        next_sc = parent_sc
        is_part = is_stacking_participant(box)
        if is_part:
            real_sc = creates_stacking_context(box)
            raw_z = box.style["z-index"]
            z = raw_z if isinstance(raw_z, int) else 0
            node = StackingContext(
                box,
                z,
                box.paint_clip,
                is_real_sc=real_sc,
                owner_block=owner_block if isinstance(box, InlineBox) else None,
            )
            if box.paint_clip is not None:
                clipped = True
            if not real_sc or z == 0:
                parent_sc.zero_children.append(node)
            elif z < 0:
                parent_sc.neg_children.append(node)
            else:
                parent_sc.pos_children.append(node)
            if real_sc:
                all_real_scs.append(node)
                next_sc = node

        if isinstance(box, InlineBox):
            next_inline_owner = box if is_part else inline_owner
            if next_inline_owner is not None:
                inline_owners[id(box)] = next_inline_owner
            if box.children:
                for child in reversed(box.children):
                    if isinstance(child, (BlockBox, InlineBox, ReplacedBox)):
                        stack.append((child, next_sc, owner_block, next_inline_owner))
        elif isinstance(box, BlockBox) and box.children:
            if box.table_role == "table" and box.has_stacking:
                _note_table_parts(box, table_of)
            children = box.children
            if (box.is_flex or box.is_grid) and any(
                not c.is_abs_pos and c.style["order"] != 0 for c in children
            ):
                children = sorted(
                    children,
                    key=lambda c: 0 if c.is_abs_pos else c.style["order"],
                )
            for child in reversed(children):
                if isinstance(child, (BlockBox, InlineBox, ReplacedBox)):
                    stack.append((child, next_sc, box, None))

    for sc in all_real_scs:
        if len(sc.neg_children) > 1:
            sc.neg_children.sort(key=_sc_z)
        if len(sc.pos_children) > 1:
            sc.pos_children.sort(key=_sc_z)

    root_sc.inline_owners = inline_owners
    root_sc.table_of = table_of
    if clipped:
        _mark_escapes(all_real_scs)
    return root_sc


def _note_table_parts(table: BlockBox, table_of: dict[int, BlockBox]) -> None:
    pending = [c for c in table.children if isinstance(c, BlockBox)]
    while pending:
        part = pending.pop()
        table_of[id(part)] = table
        if part.table_role != "cell":
            pending.extend(c for c in part.children if isinstance(c, BlockBox))


#: A clip as ``(x0, y0, x1, y1, ids of the rounded owners)``; ``None`` on an
#: axis that is not clipped.
_Bounds = tuple[float | None, float | None, float | None, float | None, frozenset]
_NOWHERE: _Bounds = (None, None, None, None, frozenset())


def _bounds(clip: ClipRect | None) -> _Bounds:
    if clip is None:
        return _NOWHERE
    owners = set()
    link = getattr(clip, "chain", None)
    while link is not None and len(owners) < _MAX_OWNERS:
        owners.add(id(link[0]))
        link = link[1]
    return (*clip, frozenset(owners))


_MAX_OWNERS = 64


def _loosest(a: _Bounds, b: _Bounds) -> _Bounds:
    """A clip that lets through everything either of ``a`` and ``b`` does."""
    x0, y0 = (
        None if p is None or q is None else min(p, q)
        for p, q in zip(a[:2], b[:2], strict=True)
    )
    x1, y1 = (
        None if p is None or q is None else max(p, q)
        for p, q in zip(a[2:4], b[2:4], strict=True)
    )
    return (x0, y0, x1, y1, a[4] & b[4])


def _within(inner: _Bounds, outer: _Bounds) -> bool:
    for i in range(4):
        limit = outer[i]
        if limit is None:
            continue
        value = inner[i]
        if value is None or (value < limit if i < 2 else value > limit):  # type: ignore[operator]
            return False
    return outer[4] <= inner[4]


def _mark_escapes(contexts: list[StackingContext]) -> None:
    """Set :attr:`StackingContext.escapes`. ``contexts`` are the real ones,
    each before the contexts inside it."""
    free: dict[int, _Bounds] = {}  # of the absolute descendants of each
    for sc in reversed(contexts):
        if is_transformed(sc.box):
            # It contains its absolute and fixed descendants, and their
            # clips are in its own coordinates: nothing of them goes up.
            continue
        found: _Bounds | None = None
        for children in (sc.neg_children, sc.zero_children, sc.pos_children):
            for child in children:
                inside = free.get(id(child))
                if child.box.is_abs_pos:
                    own = _bounds(child.paint_clip)
                    inside = own if inside is None else _loosest(own, inside)
                if inside is not None:
                    found = inside if found is None else _loosest(found, inside)
        if found is not None:
            free[id(sc)] = found
            if sc.paint_clip is not None:
                sc.escapes = not _within(found, _bounds(sc.paint_clip))


def _sc_z(sc: StackingContext) -> int:
    return sc.z_index
