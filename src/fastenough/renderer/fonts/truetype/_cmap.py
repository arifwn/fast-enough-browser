"""TrueType ``cmap`` table parser (formats 0, 4, 6, 12) (step 6g, ADR 0028)."""

from __future__ import annotations

import struct
from bisect import bisect_right
from typing import TYPE_CHECKING, Protocol

from ._tables import FontError

if TYPE_CHECKING:
    from fastenough.utils.progress import _Work

_CMAP_HEADER = struct.Struct(">HH")
_ENCODING_REC = struct.Struct(">HHI")
_FORMAT12_GROUP = struct.Struct(">III")


class CmapSubtable(Protocol):
    def lookup(self, codepoint: int) -> int: ...


class _EmptyCmap:
    def lookup(self, codepoint: int) -> int:
        return 0


class _CmapFormat0:
    __slots__ = ("_glyphs",)

    def __init__(self, glyphs: bytes, num_glyphs: int) -> None:
        if any(g >= num_glyphs for g in glyphs):
            raise FontError("cmap format 0 glyph index out of range")
        self._glyphs = glyphs

    def lookup(self, codepoint: int) -> int:
        if 0 <= codepoint < 256:
            return self._glyphs[codepoint]
        return 0


class _CmapFormat4:
    __slots__ = (
        "_data",
        "_deltas",
        "_ends",
        "_num_glyphs",
        "_range_base",
        "_range_offsets",
        "_starts",
    )

    def __init__(
        self,
        data: bytes,
        offset: int,
        length: int,
        num_glyphs: int,
        work: _Work | None = None,
    ) -> None:
        if length < 16 or offset + length > len(data):
            raise FontError("cmap format 4 subtable truncated")
        seg_count_x2 = struct.unpack_from(">H", data, offset + 6)[0]
        if seg_count_x2 < 2 or seg_count_x2 % 2 != 0:
            raise FontError("invalid cmap format 4 segCountX2")
        seg_count = seg_count_x2 // 2
        needed = 16 + 8 * seg_count
        if length < needed:
            raise FontError("cmap format 4 arrays exceed subtable length")

        ends_off = offset + 14
        starts_off = ends_off + seg_count_x2 + 2  # +2 for reservedPad
        deltas_off = starts_off + seg_count_x2
        ranges_off = deltas_off + seg_count_x2

        ends = list(struct.unpack_from(f">{seg_count}H", data, ends_off))
        starts = list(struct.unpack_from(f">{seg_count}H", data, starts_off))
        deltas = list(struct.unpack_from(f">{seg_count}h", data, deltas_off))
        range_offsets = list(struct.unpack_from(f">{seg_count}H", data, ranges_off))

        sub_end = offset + length
        prev_end = -1
        for i in range(seg_count):
            if work is not None:
                work.tick()
            s, e = starts[i], ends[i]
            if s > e or e < prev_end:
                raise FontError("cmap format 4 segments are invalid or out of order")
            prev_end = e
            ro = range_offsets[i]
            if ro != 0:
                slot_off = ranges_off + 2 * i + ro
                last_off = slot_off + 2 * (e - s)
                if slot_off < ranges_off + seg_count_x2 or last_off + 2 > sub_end:
                    raise FontError("cmap format 4 idRangeOffset out of bounds")

        self._data = data
        self._ends = ends
        self._starts = starts
        self._deltas = deltas
        self._range_offsets = range_offsets
        self._range_base = ranges_off
        self._num_glyphs = num_glyphs

    def lookup(self, codepoint: int) -> int:
        if not 0 <= codepoint <= 0xFFFF:
            return 0
        # bisect_left finds the first segment with end >= codepoint.
        ends = self._ends
        lo, hi = 0, len(ends)
        while lo < hi:
            mid = (lo + hi) >> 1
            if ends[mid] < codepoint:
                lo = mid + 1
            else:
                hi = mid
        if lo >= len(ends):
            return 0
        if codepoint < self._starts[lo]:
            return 0
        ro = self._range_offsets[lo]
        if ro == 0:
            gid = (codepoint + self._deltas[lo]) & 0xFFFF
        else:
            slot = self._range_base + 2 * lo + ro + 2 * (codepoint - self._starts[lo])
            raw = struct.unpack_from(">H", self._data, slot)[0]
            if raw == 0:
                return 0
            gid = (raw + self._deltas[lo]) & 0xFFFF
        if gid >= self._num_glyphs:
            raise FontError(f"cmap glyph index {gid} >= numGlyphs ({self._num_glyphs})")
        return gid


class _CmapFormat6:
    __slots__ = ("_first_code", "_glyphs")

    def __init__(
        self, first_code: int, glyphs: tuple[int, ...], num_glyphs: int
    ) -> None:
        if any(g >= num_glyphs for g in glyphs):
            raise FontError("cmap format 6 glyph index out of range")
        self._first_code = first_code
        self._glyphs = glyphs

    def lookup(self, codepoint: int) -> int:
        idx = codepoint - self._first_code
        if 0 <= idx < len(self._glyphs):
            return self._glyphs[idx]
        return 0


class _CmapFormat12:
    __slots__ = ("_ends", "_gids", "_num_glyphs", "_starts")

    def __init__(
        self,
        data: bytes,
        offset: int,
        length: int,
        num_glyphs: int,
        work: _Work | None = None,
    ) -> None:
        if length < 16 or offset + length > len(data):
            raise FontError("cmap format 12 subtable truncated")
        num_groups = struct.unpack_from(">I", data, offset + 12)[0]
        if num_groups > (length - 16) // 12:
            raise FontError("cmap format 12 numGroups exceeds subtable length")
        starts: list[int] = []
        ends: list[int] = []
        gids: list[int] = []
        append_s = starts.append
        append_e = ends.append
        append_g = gids.append
        prev_end = -1
        pos = offset + 16
        end_pos = pos + num_groups * 12
        for s, e, g in _FORMAT12_GROUP.iter_unpack(data[pos:end_pos]):
            if work is not None:
                work.tick()
            if s > e or s <= prev_end:
                raise FontError("cmap format 12 groups are invalid or out of order")
            if g + (e - s) >= num_glyphs:
                raise FontError("cmap format 12 glyph index out of range")
            prev_end = e
            append_s(s)
            append_e(e)
            append_g(g)

        self._starts = starts
        self._ends = ends
        self._gids = gids
        self._num_glyphs = num_glyphs

    def lookup(self, codepoint: int) -> int:
        if codepoint < 0:
            return 0
        idx = bisect_right(self._starts, codepoint) - 1
        if idx >= 0 and codepoint <= self._ends[idx]:
            return self._gids[idx] + (codepoint - self._starts[idx])
        return 0


def _subtable_priority(platform_id: int, encoding_id: int, fmt: int) -> int:
    """Rank supported ``cmap`` subtables; higher is preferred."""
    if fmt == 12:
        if (platform_id, encoding_id) == (3, 10):
            return 100
        if (platform_id, encoding_id) == (0, 4):
            return 95
        if (platform_id, encoding_id) == (0, 6):
            return 90
        if platform_id == 0:
            return 85
        return 70
    if fmt in (4, 6):
        if (platform_id, encoding_id) == (3, 1):
            return 60 if fmt == 4 else 55
        if (platform_id, encoding_id) == (0, 3):
            return 58 if fmt == 4 else 53
        if platform_id == 0:
            return 50
        if (platform_id, encoding_id) == (3, 0):
            return 30
        if (platform_id, encoding_id) == (1, 0):
            return 20
        return 10
    if fmt == 0:
        if (platform_id, encoding_id) == (1, 0):
            return 15
        return 5
    return -1


def parse_cmap(data: bytes, num_glyphs: int, work: _Work | None = None) -> CmapSubtable:
    """Parse ``cmap`` and pick the best supported subtable."""
    n = len(data)
    if n < 4:
        raise FontError("cmap table too short")
    version, num_tables = _CMAP_HEADER.unpack_from(data, 0)
    if version != 0:
        raise FontError(f"unsupported cmap version {version}")
    if 4 + num_tables * 8 > n:
        raise FontError("cmap encoding records exceed table length")

    best_rank = -1
    best_fmt = -1
    best_offset = 0
    pos = 4
    for _ in range(num_tables):
        plat, enc, sub_off = _ENCODING_REC.unpack_from(data, pos)
        pos += 8
        if sub_off > n - 4:
            raise FontError("cmap subtable offset out of bounds")
        fmt = struct.unpack_from(">H", data, sub_off)[0]
        if fmt not in (0, 4, 6, 12):
            continue
        rank = _subtable_priority(plat, enc, fmt)
        if rank > best_rank:
            best_rank = rank
            best_fmt = fmt
            best_offset = sub_off

    if best_rank < 0:
        raise FontError("cmap has no supported subtable (formats 0, 4, 6, 12)")

    if best_fmt == 0:
        if best_offset + 6 > n:
            raise FontError("cmap format 0 header truncated")
        length = struct.unpack_from(">H", data, best_offset + 2)[0]
        if length < 262 or best_offset + length > n:
            raise FontError("cmap format 0 length out of bounds")
        return _CmapFormat0(data[best_offset + 6 : best_offset + 262], num_glyphs)

    if best_fmt == 4:
        length = struct.unpack_from(">H", data, best_offset + 2)[0]
        return _CmapFormat4(data, best_offset, length, num_glyphs, work=work)

    if best_fmt == 6:
        if best_offset + 10 > n:
            raise FontError("cmap format 6 header truncated")
        _fmt, length, _lang, first_code, entry_count = struct.unpack_from(
            ">5H", data, best_offset
        )
        if best_offset + length > n or length < 10 + 2 * entry_count:
            raise FontError("cmap format 6 length out of bounds")
        glyphs = struct.unpack_from(f">{entry_count}H", data, best_offset + 10)
        return _CmapFormat6(first_code, glyphs, num_glyphs)

    # format 12
    if best_offset + 16 > n:
        raise FontError("cmap format 12 header truncated")
    length = struct.unpack_from(">I", data, best_offset + 4)[0]
    return _CmapFormat12(data, best_offset, length, num_glyphs, work=work)
