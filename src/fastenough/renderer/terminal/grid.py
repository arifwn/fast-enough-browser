"""Dump a ``TextGrid`` with its images as a single terminal byte stream (step 1d)."""

from __future__ import annotations

from ..backends.text import _VALID_DEPTHS, ImagePlacement, TextGrid, _render_ansi_row
from .iterm2 import encode_iterm2
from .kitty import encode_kitty
from .sixel import DEFAULT_MAX_PIXELS, encode_sixel

__all__ = ["grid_to_terminal"]

_VALID_PROTOCOLS = frozenset({"kitty", "iterm2", "sixel"})


def grid_to_terminal(
    grid: TextGrid,
    *,
    protocol: str | None = None,
    depth: str = "truecolor",
    cell_size: tuple[int, int] = (8, 16),
) -> bytes:
    """Serialize ``grid`` and its image placements to terminal escape sequences.

    When ``protocol`` is ``None``, returns ``grid.to_ansi(depth)`` encoded as
    UTF-8. Otherwise draws each placement using ``protocol`` (``"kitty"``,
    ``"iterm2"``, or ``"sixel"``) and skips its covered cells with ``CSI n C``
    so the terminal never overwrites image pixels with spaces.
    """
    if protocol is not None and protocol not in _VALID_PROTOCOLS:
        raise ValueError(
            f"Unknown terminal protocol {protocol!r}; expected None or one of {sorted(_VALID_PROTOCOLS)}"
        )
    if depth not in _VALID_DEPTHS:
        raise ValueError(f"Unknown color depth: {depth!r}")
    if (
        not isinstance(cell_size, tuple)
        or len(cell_size) != 2
        or not isinstance(cell_size[0], int)
        or not isinstance(cell_size[1], int)
        or isinstance(cell_size[0], bool)
        or isinstance(cell_size[1], bool)
        or cell_size[0] <= 0
        or cell_size[1] <= 0
    ):
        raise ValueError(
            f"cell_size must be a (width, height) pair of positive ints, got {cell_size!r}"
        )

    if protocol is None:
        return grid.to_ansi(depth).encode("utf-8")

    cell_w, cell_h = cell_size
    num_rows = len(grid.rows)
    active: list[ImagePlacement] = []
    for p in grid.images:
        if (
            p.rows <= 0
            or p.columns <= 0
            or p.image.width <= 0
            or p.image.height <= 0
            or not (0 <= p.row < num_rows)
        ):
            continue
        if protocol == "sixel":
            pw = p.columns * cell_w
            ph = p.rows * cell_h
            if pw * ph > DEFAULT_MAX_PIXELS:
                continue
        active.append(p)

    if not active:
        return grid.to_ansi(depth).encode("utf-8")

    starts_at: dict[int, list[ImagePlacement]] = {}
    covered_cols: dict[int, set[int]] = {}
    max_image_row = 0

    for p in active:
        starts_at.setdefault(p.row, []).append(p)
        end_row = min(num_rows, p.row + p.rows)
        max_image_row = max(max_image_row, end_row - 1)
        col_end = p.column + p.columns
        for r in range(p.row, end_row):
            cols_set = covered_cols.get(r)
            if cols_set is None:
                cols_set = set()
                covered_cols[r] = cols_set
            cols_set.update(range(p.column, col_end))

    kitty_counts: dict[int, int] = {}
    kitty_ids: dict[int, int] = {}
    kitty_transmitted: set[int] = set()
    if protocol == "kitty":
        for p in active:
            iid = id(p.image)
            kitty_counts[iid] = kitty_counts.get(iid, 0) + 1
        next_id = 1
        for p in active:
            iid = id(p.image)
            if kitty_counts[iid] > 1 and iid not in kitty_ids:
                kitty_ids[iid] = next_id
                next_id += 1

    def _encode_placement(p: ImagePlacement) -> bytes:
        if protocol == "kitty":
            iid = id(p.image)
            assigned_id = kitty_ids.get(iid)
            if assigned_id is None:
                return encode_kitty(
                    p.image,
                    p.columns,
                    p.rows,
                    source=p.source,
                    action="transmit-and-place",
                )
            if iid not in kitty_transmitted:
                kitty_transmitted.add(iid)
                return encode_kitty(
                    p.image,
                    p.columns,
                    p.rows,
                    source=p.source,
                    image_id=assigned_id,
                    action="transmit-and-place",
                )
            return encode_kitty(
                p.image,
                p.columns,
                p.rows,
                source=p.source,
                image_id=assigned_id,
                action="place",
            )
        if protocol == "iterm2":
            return encode_iterm2(p.image, p.columns, p.rows, source=p.source)
        return encode_sixel(
            p.image, p.columns * cell_w, p.rows * cell_h, source=p.source
        )

    rendered_lines: list[bytes] = []
    for r, row in enumerate(grid.rows):
        row_parts: list[bytes] = []
        placements_here = starts_at.get(r)
        if placements_here:
            reserve = max(p.rows - 1 for p in placements_here)
            if reserve > 0:
                row_parts.append(b"\n" * reserve + f"\x1b[{reserve}A".encode("ascii"))
            for p in placements_here:
                encoded = _encode_placement(p)
                row_parts.append(
                    b"\x1b7"
                    + f"\x1b[{p.column + 1}G".encode("ascii")
                    + encoded
                    + b"\x1b8"
                )
        skip = covered_cols.get(r)
        text_str = _render_ansi_row(
            row, depth, skip_cols=frozenset(skip) if skip else None
        )
        if text_str:
            row_parts.append(text_str.encode("utf-8"))
        rendered_lines.append(b"".join(row_parts))

    while len(rendered_lines) - 1 > max_image_row and not rendered_lines[-1]:
        rendered_lines.pop()

    return b"\n".join(rendered_lines)
