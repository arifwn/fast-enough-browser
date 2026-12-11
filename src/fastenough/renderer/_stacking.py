"""Shared CSS 2.2 Appendix E stacking context tree for both painters."""

from __future__ import annotations

from .boxes import BlockBox, Box, InlineBox, ReplacedBox
from .layout.position import ClipRect

__all__ = [
    "StackingContext",
    "build_stacking_tree",
    "creates_stacking_context",
    "is_stacking_participant",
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
        or style["transform"] != "none"
        or style["isolation"] == "isolate"
        or style["mix-blend-mode"] != "normal"
        or style["filter"] != "none"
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
        "inline_owners",
        "is_real_sc",
        "neg_children",
        "owner_block",
        "paint_clip",
        "pos_children",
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
        self.z_index = z_index
        self.paint_clip = paint_clip
        self.is_real_sc = is_real_sc
        self.owner_block = owner_block
        self.inline_owners: dict[int, InlineBox] | None = None
        self.neg_children: list[StackingContext] = []
        self.zero_children: list[StackingContext] = []
        self.pos_children: list[StackingContext] = []


def build_stacking_tree(root: BlockBox) -> StackingContext:
    """Build the Appendix E stacking context tree iteratively from ``root``."""
    root_sc = StackingContext(root, 0, root.paint_clip, is_real_sc=True)
    # Stack entries: (box, enclosing_real_sc, owner_block, inline_owner)
    stack: list[tuple[Box, StackingContext, BlockBox, InlineBox | None]] = [
        (child, root_sc, root, None) for child in reversed(root.children)
    ]
    all_real_scs: list[StackingContext] = [root_sc]
    inline_owners: dict[int, InlineBox] = {}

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
    return root_sc


def _sc_z(sc: StackingContext) -> int:
    return sc.z_index
