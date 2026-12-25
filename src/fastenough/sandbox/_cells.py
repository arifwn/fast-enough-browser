"""The rows of a cell frame, as bytes (they are most of a large frame).

In a message the rows are one piece of the raw bytes, in the host's byte order
(both ends are on the same machine):

- four 32-bit counts: rows, cells, distinct cells, bytes of text;
- the length of each row, 32 bits;
- one 32-bit index per cell into the table of distinct cells;
- the table, :data:`RECORD` per distinct cell: the length of its text in
  bytes, its flags, which colours it has (1 foreground, 2 background), the two
  colours and its link;
- the text of the table's cells, UTF-8, in the table's order.

Every count, size and index is checked before a cell is built. The decoded rows
are the lists :meth:`~fastenough.renderer.TextGrid.to_data` makes, except that
equal cells are one object, so a reader must not change a cell.
"""

from __future__ import annotations

import struct
from array import array
from typing import Any

from ._schema import Blob, Check, MessageError

__all__ = ["MAX_CELLS", "Rows", "cut"]

MAX_CELLS = 2_000_000
MAX_ROWS = 200_000
MAX_DISTINCT = 150_000
MAX_CELL_TEXT = 100_000  # bytes of one cell's text
MAX_TEXT_BYTES = 4 * 1024 * 1024  # of all the distinct cells

COUNTS = struct.Struct("=IIII")
RECORD = struct.Struct("=IBB3s3sQ")
_NONE = b"\0\0\0"
_MAX_BYTES = (
    COUNTS.size
    + 4 * (MAX_ROWS + MAX_CELLS)
    + RECORD.size * MAX_DISTINCT
    + MAX_TEXT_BYTES
)


def _color(value: Any) -> bytes:
    if value is None:
        return _NONE
    if type(value) not in (list, tuple) or len(value) != 3:
        raise MessageError("bad colour")
    for channel in value:
        if type(channel) is not int or not 0 <= channel <= 255:
            raise MessageError("bad colour")
    return bytes(value)


def _record(cell: Any) -> tuple[bytes, bytes]:
    """The record and the text of one cell."""
    if type(cell) not in (list, tuple) or len(cell) != 5:
        raise MessageError("expected a cell")
    char, fg, bg, flags, link = cell
    if type(char) is not str:
        raise MessageError("bad cell text")
    text = char.encode("utf-8", "surrogatepass")
    if len(text) > MAX_CELL_TEXT:
        raise MessageError("bad cell text")
    if type(flags) is not int or not 0 <= flags <= 31:
        raise MessageError("bad cell flags")
    if type(link) is not int or not 0 <= link <= 2**53:
        raise MessageError("bad cell link")
    mask = (fg is not None) | (bg is not None) << 1
    record = RECORD.pack(len(text), flags, mask, _color(fg), _color(bg), link)
    return record, text


def pack(rows: Any) -> bytes:
    if type(rows) not in (list, tuple) or len(rows) > MAX_ROWS:
        raise MessageError("expected rows")
    lengths = array("I")
    indices = array("I")
    records: list[bytes] = []
    texts: list[bytes] = []
    seen: dict[tuple[Any, ...], int] = {}
    size = 0
    for row in rows:
        if type(row) not in (list, tuple):
            raise MessageError("expected a row")
        if len(indices) + len(row) > MAX_CELLS:
            raise MessageError("too many cells")
        lengths.append(len(row))
        for cell in row:
            try:
                char, fg, bg, flags, link = cell
                key = (
                    char,
                    None if fg is None else tuple(fg),
                    None if bg is None else tuple(bg),
                    flags,
                    link,
                )
                index = seen.get(key)
            except (TypeError, ValueError):
                raise MessageError("expected a cell") from None
            if index is None:
                record, text = _record(cell)
                size += len(text)
                if len(records) >= MAX_DISTINCT or size > MAX_TEXT_BYTES:
                    raise MessageError("too many different cells")
                index = seen[key] = len(records)
                records.append(record)
                texts.append(text)
            indices.append(index)
    counts = COUNTS.pack(len(lengths), len(indices), len(records), size)
    return b"".join((counts, lengths.tobytes(), indices.tobytes(), *records, *texts))


def cut(frame: dict[str, Any]) -> None:
    """Cut the rows of ``frame`` to what one message may hold, and say so in
    ``truncated``. Without it a large page would fail as a whole."""
    rows = frame["rows"]
    total = sum(map(len, rows))
    # A cell's text is rarely long: this much cannot pass any limit.
    if (
        len(rows) <= MAX_ROWS
        and total <= MAX_DISTINCT
        and sum(len(cell[0]) for row in rows for cell in row) * 4 <= MAX_TEXT_BYTES
    ):
        return
    seen: set[tuple[Any, ...]] = set()
    cells = size = 0
    for index, row in enumerate(rows):
        cells += len(row)
        for char, fg, bg, flags, link in row:
            key = (
                char,
                None if fg is None else tuple(fg),
                None if bg is None else tuple(bg),
                flags,
                link,
            )
            if key not in seen:
                seen.add(key)
                size += len(char.encode("utf-8", "surrogatepass"))
        if (
            index >= MAX_ROWS
            or cells > MAX_CELLS
            or len(seen) > MAX_DISTINCT
            or size > MAX_TEXT_BYTES
        ):
            del rows[index:]
            frame["truncated"] = True
            return


def unpack(data: memoryview, blob: Blob) -> list[list[list[Any]]]:
    if len(data) < COUNTS.size:
        raise MessageError("cells cut short")
    row_count, cell_count, distinct, text_size = COUNTS.unpack_from(data)
    if (
        row_count > MAX_ROWS
        or cell_count > MAX_CELLS
        or distinct > min(MAX_DISTINCT, cell_count)
        or text_size > MAX_TEXT_BYTES
    ):
        raise MessageError("too many cells")
    cells_at = COUNTS.size + 4 * row_count
    table_at = cells_at + 4 * cell_count
    text_at = table_at + RECORD.size * distinct
    if len(data) != text_at + text_size:
        raise MessageError("cells of the wrong size")
    lengths = data[COUNTS.size : cells_at].cast("I")
    indices = data[cells_at:table_at].cast("I")
    if sum(lengths) != cell_count:
        raise MessageError("rows that do not match the cells")
    if cell_count and max(indices) >= distinct:
        raise MessageError("a cell of no kind")
    table: list[list[Any]] = []
    position = text_at
    for length, flags, mask, fg, bg, link in RECORD.iter_unpack(data[table_at:text_at]):
        if length > MAX_CELL_TEXT or length > len(data) - position:
            raise MessageError("bad cell text")
        if flags > 31 or link > 2**53 or mask > 3:
            raise MessageError("bad cell")
        if (not mask & 1 and fg != _NONE) or (not mask & 2 and bg != _NONE):
            raise MessageError("bad colour")
        text = blob.text(data[position : position + length])
        position += length
        table.append(
            [
                text,
                list(fg) if mask & 1 else None,
                list(bg) if mask & 2 else None,
                flags,
                link,
            ]
        )
    if position != len(data):
        raise MessageError("text that no cell names")
    kind = table.__getitem__
    rows = []
    start = 0
    for length in lengths:
        rows.append(list(map(kind, indices[start : start + length])))
        start += length
    return rows


class Rows(Check):
    """The rows of a cell frame."""

    def enc(self, value: Any, blob: Blob) -> Any:
        return blob.add(pack(value))

    def dec(self, value: Any, blob: Blob) -> Any:
        return unpack(blob.view(value, _MAX_BYTES), blob)
