"""CFF version 1 and Type 2 charstrings (step 6h-4, ADR 0037).

Follows Adobe Technical Notes #5176 (CFF) and #5177 (Type 2 charstrings).
Opening a ``CFF `` table reads the header, the Top DICT and the INDEX headers
only. A charstring, a subroutine or a Private DICT is read when a glyph needs
it, so a font with tens of thousands of glyphs opens in constant time apart
from the tables that have to be checked as a whole.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from typing import TYPE_CHECKING

from fastenough.renderer.vector.path import CLOSE, CUBIC, LINE, MOVE, Path

from ._tables import FontError

if TYPE_CHECKING:
    from fastenough.utils.progress import _Work

#: Type 2 implementation limits (TN #5177, appendix B).
MAX_STACK = 48
MAX_SUBR_DEPTH = 10
MAX_TRANSIENT = 32
#: Operators run for one glyph, subroutine calls and returns included.
MAX_CHARSTRING_OPERATORS = 100_000
#: Segment end and control points in one glyph.
MAX_CFF_POINTS = 100_000
#: Largest coordinate or computed operand, in charstring units.
MAX_COORDINATE = 1_000_000.0
_MAX_REAL_NIBBLES = 64

# DICT operators; two-byte ones are 1200 plus the second byte.
_CHARSET = 15
_CHARSTRINGS = 17
_PRIVATE = 18
_SUBRS = 19
_CHARSTRING_TYPE = 1206
_FONT_MATRIX = 1207
_ROS = 1230
_FDARRAY = 1236
_FDSELECT = 1237

#: StandardEncoding codes above 160, in the order of their SIDs from 96
#: (TN #5176, appendix B). Codes 32 to 126 are SIDs 1 to 95.
_STANDARD_HIGH = (
    161, 162, 163, 164, 165, 166, 167, 168, 169, 170, 171, 172, 173, 174, 175,
    177, 178, 179, 180, 182, 183, 184, 185, 186, 187, 188, 189, 191, 193, 194,
    195, 196, 197, 198, 199, 200, 202, 203, 205, 206, 207, 208, 225, 227, 232,
    233, 234, 235, 241, 245, 248, 249, 250, 251,
)  # fmt: skip
_STANDARD_SIDS = {code: code - 31 for code in range(32, 127)} | {
    code: sid for sid, code in enumerate(_STANDARD_HIGH, 96)
}
#: Glyphs named by the predefined ISOAdobe charset.
_ISO_ADOBE_GLYPHS = 229


class Index:
    """A CFF INDEX. Offsets are checked when an item is read."""

    __slots__ = ("_base", "_data", "_last", "_off_size", "_offsets", "count", "end")

    def __init__(self, data: bytes, pos: int) -> None:
        if pos < 0 or pos + 2 > len(data):
            raise FontError("CFF INDEX outside the table")
        self._data = data
        self.count = int.from_bytes(data[pos : pos + 2])
        if not self.count:
            self._off_size = self._offsets = self._base = self._last = 0
            self.end = pos + 2
            return
        if pos + 3 > len(data):
            raise FontError("truncated CFF INDEX")
        off_size = data[pos + 2]
        if not 1 <= off_size <= 4:
            raise FontError(f"invalid CFF INDEX offSize {off_size}")
        self._off_size = off_size
        self._offsets = pos + 3
        # Object offsets count from the byte before the object data.
        self._base = self._offsets + (self.count + 1) * off_size - 1
        if self._base >= len(data):
            raise FontError("truncated CFF INDEX offsets")
        self._last = self._offset(self.count)
        if self._offset(0) != 1 or not 1 <= self._last <= len(data) - self._base:
            raise FontError("CFF INDEX offsets outside the table")
        self.end = self._base + self._last

    def _offset(self, i: int) -> int:
        at = self._offsets + i * self._off_size
        return int.from_bytes(self._data[at : at + self._off_size])

    def __len__(self) -> int:
        return self.count

    def __getitem__(self, i: int) -> bytes:
        if not 0 <= i < self.count:
            raise FontError(f"CFF INDEX item {i} out of range")
        start = self._offset(i)
        end = self._offset(i + 1)
        if not 1 <= start <= end <= self._last:
            raise FontError("CFF INDEX offsets go backwards or past the end")
        return self._data[self._base + start : self._base + end]


def _real(data: bytes, pos: int) -> tuple[float, int]:
    text: list[str] = []
    symbols = "0123456789.EE?-"
    while pos < len(data):
        byte = data[pos]
        pos += 1
        for nibble in (byte >> 4, byte & 15):
            if nibble == 15:
                try:
                    value = float("".join(text))
                except ValueError as exc:
                    raise FontError("invalid CFF real number") from exc
                if not math.isfinite(value):
                    raise FontError("non-finite CFF real number")
                return value, pos
            if nibble == 13 or len(text) >= _MAX_REAL_NIBBLES:
                raise FontError("invalid CFF real number")
            text.append("E-" if nibble == 12 else symbols[nibble])
    raise FontError("truncated CFF real number")


def parse_dict(data: bytes) -> dict[int, list[float]]:
    """Parse a DICT into ``{operator: operands}``."""
    result: dict[int, list[float]] = {}
    stack: list[float] = []
    pos = 0
    n = len(data)
    while pos < n:
        b0 = data[pos]
        pos += 1
        if b0 <= 21:
            op = b0
            if b0 == 12:
                if pos >= n:
                    raise FontError("truncated CFF DICT operator")
                op = 1200 + data[pos]
                pos += 1
            result[op] = stack
            stack = []
            continue
        value: float
        if 32 <= b0 <= 246:
            value = b0 - 139
        elif 247 <= b0 <= 254:
            if pos >= n:
                raise FontError("truncated CFF DICT number")
            if b0 <= 250:
                value = (b0 - 247) * 256 + data[pos] + 108
            else:
                value = -(b0 - 251) * 256 - data[pos] - 108
            pos += 1
        elif b0 in (28, 29):
            size = 2 if b0 == 28 else 4
            if pos + size > n:
                raise FontError("truncated CFF DICT number")
            value = int.from_bytes(data[pos : pos + size], signed=True)
            pos += size
        elif b0 == 30:
            value, pos = _real(data, pos)
        else:
            raise FontError(f"reserved CFF DICT byte {b0}")
        if len(stack) >= MAX_STACK:
            raise FontError("CFF DICT operand stack overflow")
        stack.append(value)
    if stack:
        raise FontError("CFF DICT ends without an operator")
    return result


def _integer(entries: dict[int, list[float]], op: int, position: int = 0) -> int:
    operands = entries[op]
    if position >= len(operands):
        raise FontError("missing CFF DICT operand")
    value = operands[position]
    if value != int(value) or value < 0:
        raise FontError("CFF DICT offset is not a non-negative integer")
    return int(value)


def _matrix(entries: dict[int, list[float]]) -> tuple[float, ...] | None:
    operands = entries.get(_FONT_MATRIX)
    if operands is None:
        return None
    if len(operands) != 6 or any(abs(v) > MAX_COORDINATE for v in operands):
        raise FontError("invalid CFF FontMatrix")
    return tuple(float(v) for v in operands)


def _bias(count: int) -> int:
    if count < 1240:
        return 107
    return 1131 if count < 33900 else 32768


def _concatenate(
    first: tuple[float, ...] | None, second: tuple[float, ...] | None
) -> tuple[float, ...] | None:
    """The matrix applying ``first`` and then ``second``; ``None`` is absent."""
    if first is None or second is None:
        return first if second is None else second
    a, b, c, d, e, f = first
    g, h, i, j, k, m = second
    return (
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + m,
    )


class _Private:
    """Local subroutines and the transform to font units of one Font DICT."""

    __slots__ = ("matrix", "subrs")

    def __init__(
        self, subrs: Index | None, matrix: tuple[float, ...] | None = None
    ) -> None:
        self.subrs = subrs
        self.matrix = matrix


class _Glyph:
    """The path built by one glyph's charstrings."""

    __slots__ = ("accent", "coords", "moved", "open", "operators", "verbs", "x", "y")

    def __init__(self) -> None:
        self.accent: tuple[float, float, int, int] | None = None
        self.verbs = bytearray()
        self.coords: list[float] = []
        self.operators = 0
        self.x = 0.0
        self.y = 0.0
        self.open = False
        self.moved = False

    def move(self, dx: float, dy: float) -> None:
        self.close()
        self.x += dx
        self.y += dy
        self.moved = True

    def close(self) -> None:
        if self.open:
            self.verbs.append(CLOSE)
            self.open = False

    def _begin(self) -> None:
        if not self.open:
            if not self.moved:
                raise FontError("charstring draws before its first moveto")
            self.verbs.append(MOVE)
            self.coords += (self.x, self.y)
            self.open = True

    def line(self, dx: float, dy: float) -> None:
        self._begin()
        self.x += dx
        self.y += dy
        self.verbs.append(LINE)
        self.coords += (self.x, self.y)

    def curve(
        self, dxa: float, dya: float, dxb: float, dyb: float, dxc: float, dyc: float
    ) -> None:
        self._begin()
        x1 = self.x + dxa
        y1 = self.y + dya
        x2 = x1 + dxb
        y2 = y1 + dyb
        self.x = x2 + dxc
        self.y = y2 + dyc
        self.verbs.append(CUBIC)
        self.coords += (x1, y1, x2, y2, self.x, self.y)


class _FDSelect:
    """Glyph ID to Font DICT number, formats 0 and 3."""

    def __init__(
        self, data: bytes, pos: int, num_glyphs: int, work: _Work | None
    ) -> None:
        if pos >= len(data):
            raise FontError("CFF FDSelect outside the table")
        self._firsts: list[int] | None = None
        fmt = data[pos]
        if fmt == 0:
            self._fds = data[pos + 1 : pos + 1 + num_glyphs]
            if len(self._fds) != num_glyphs:
                raise FontError("truncated CFF FDSelect")
            return
        if fmt != 3:
            raise FontError(f"unsupported CFF FDSelect format {fmt}")
        count = int.from_bytes(data[pos + 1 : pos + 3])
        end = pos + 3 + 3 * count
        if not count or end + 2 > len(data):
            raise FontError("truncated CFF FDSelect")
        firsts: list[int] = []
        for at in range(pos + 3, end, 3):
            if work is not None:
                work.tick()
            first = data[at] << 8 | data[at + 1]
            if first <= (firsts[-1] if firsts else -1):
                raise FontError("CFF FDSelect ranges are out of order")
            firsts.append(first)
        sentinel = int.from_bytes(data[end : end + 2])
        if firsts[0] != 0 or not firsts[-1] < sentinel == num_glyphs:
            raise FontError("CFF FDSelect ranges do not cover the glyphs")
        self._firsts = firsts
        self._fds = data[pos + 5 : end : 3]

    def __getitem__(self, glyph_id: int) -> int:
        if self._firsts is None:
            return self._fds[glyph_id]
        return self._fds[bisect_right(self._firsts, glyph_id) - 1]


class CffOutlines:
    """Glyph outlines of a CFF version 1 table, name- or CID-keyed, read on demand."""

    def __init__(
        self,
        data: bytes,
        num_glyphs: int,
        units_per_em: int,
        work: _Work | None = None,
    ) -> None:
        if len(data) < 4:
            raise FontError("CFF table too short")
        if data[0] != 1:
            raise FontError(f"unsupported CFF major version {data[0]}")
        if data[2] < 4:
            raise FontError("invalid CFF header size")
        self._data = data
        self._units_per_em = units_per_em
        names = Index(data, data[2])
        tops = Index(data, names.end)
        if len(names) != 1 or len(tops) != 1:
            raise FontError("a CFF table in an OpenType font holds one font")
        strings = Index(data, tops.end)
        self._gsubrs = Index(data, strings.end)
        top = parse_dict(tops[0])
        if top.get(_CHARSTRING_TYPE, [2]) != [2]:
            raise FontError("only Type 2 charstrings are supported")
        if _CHARSTRINGS not in top:
            raise FontError("CFF font has no CharStrings")
        self._charstrings = Index(data, _integer(top, _CHARSTRINGS))
        if len(self._charstrings) != num_glyphs:
            raise FontError("CFF CharStrings count differs from maxp numGlyphs")
        self._top_matrix = _matrix(top)
        self._top = top
        self._privates: dict[int, _Private] = {}
        self._sids: dict[int, int] | None = None
        self._fd_array: Index | None = None
        self._fd_select: _FDSelect | None = None
        if _ROS in top:
            if _FDARRAY not in top or _FDSELECT not in top:
                raise FontError("CID-keyed CFF font without FDArray or FDSelect")
            self._fd_array = Index(data, _integer(top, _FDARRAY))
            self._fd_select = _FDSelect(
                data, _integer(top, _FDSELECT), num_glyphs, work
            )

    def _read_private(self, entries: dict[int, list[float]]) -> Index | None:
        if _PRIVATE not in entries:
            return None
        size = _integer(entries, _PRIVATE, 0)
        offset = _integer(entries, _PRIVATE, 1)
        if offset > len(self._data) or size > len(self._data) - offset:
            raise FontError("CFF Private DICT outside the table")
        private = parse_dict(self._data[offset : offset + size])
        if _SUBRS not in private:
            return None
        # The Subrs offset counts from the start of the Private DICT.
        return Index(self._data, offset + _integer(private, _SUBRS))

    def _private_for(self, glyph_id: int) -> _Private:
        fd = 0 if self._fd_select is None else self._fd_select[glyph_id]
        private = self._privates.get(fd)
        if private is None:
            if self._fd_array is None:
                entries, matrix = self._top, self._top_matrix
            else:
                if fd >= len(self._fd_array):
                    raise FontError(f"CFF FDSelect names a missing font DICT {fd}")
                entries = parse_dict(self._fd_array[fd])
                matrix = _concatenate(_matrix(entries), self._top_matrix)
            private = _Private(self._read_private(entries), matrix)
            self._privates[fd] = private
        return private

    def glyph_path(self, glyph_id: int) -> Path:
        """Interpret one glyph's charstring into a path in font units."""
        if not 0 <= glyph_id < len(self._charstrings):
            raise FontError(f"glyph id {glyph_id} out of range")
        private = self._private_for(glyph_id)
        glyph = _Glyph()
        self._run(glyph, self._charstrings[glyph_id], private)
        if glyph.accent is not None:
            self._accented(glyph, private)
        glyph.close()
        coords = glyph.coords
        if coords and not (
            -MAX_COORDINATE <= min(coords) and max(coords) <= MAX_COORDINATE
        ):
            raise FontError("glyph coordinates out of range")
        return Path(glyph.verbs, self._to_font_units(coords, private.matrix))

    def _accented(self, glyph: _Glyph, private: _Private) -> None:
        """The deprecated ``endchar`` form of Type 1's ``seac``."""
        assert glyph.accent is not None
        adx, ady, base, accent = glyph.accent
        for code, x, y in ((base, 0.0, 0.0), (accent, adx, ady)):
            component = self._standard_glyph(code)
            glyph.close()
            glyph.accent = None
            glyph.moved = False
            glyph.x, glyph.y = x, y
            self._run(glyph, self._charstrings[component], private)
            if glyph.accent is not None:
                raise FontError("seac accents cannot nest")

    def _standard_glyph(self, code: int) -> int:
        """The glyph the charset gives a StandardEncoding code."""
        if self._fd_array is not None:
            raise FontError("seac is not valid in a CID-keyed font")
        sid = _STANDARD_SIDS.get(code)
        if sid is not None:
            if self._sids is None:
                self._sids = self._read_charset()
            glyph_id = self._sids.get(sid)
            if glyph_id is not None:
                return glyph_id
        raise FontError(f"seac names a missing glyph for code {code}")

    def _read_charset(self) -> dict[int, int]:
        """Map SID to glyph ID; only ``seac`` needs it."""
        num_glyphs = len(self._charstrings)
        offset = _integer(self._top, _CHARSET) if _CHARSET in self._top else 0
        if offset == 0:
            return {sid: sid for sid in range(min(num_glyphs, _ISO_ADOBE_GLYPHS))}
        data = self._data
        if offset <= 2 or offset >= len(data):
            raise FontError("unsupported CFF charset for seac")
        fmt = data[offset]
        if fmt > 2:
            raise FontError(f"unsupported CFF charset format {fmt}")
        sids = {0: 0}
        pos = offset + 1
        glyph_id = 1
        while glyph_id < num_glyphs:
            size = 2 if fmt == 0 else 3 if fmt == 1 else 4
            if pos + size > len(data):
                raise FontError("truncated CFF charset")
            sid = data[pos] << 8 | data[pos + 1]
            left = 0 if fmt == 0 else int.from_bytes(data[pos + 2 : pos + size])
            pos += size
            for i in range(min(left + 1, num_glyphs - glyph_id)):
                sids.setdefault(sid + i, glyph_id)
                glyph_id += 1
        return sids

    def _to_font_units(
        self, coords: list[float], matrix: tuple[float, ...] | None
    ) -> list[float]:
        """Apply FontMatrix, whose default maps 1000 units to one em."""
        scale = self._units_per_em
        a, b, c, d, e, f = (
            (v * scale for v in matrix)
            if matrix is not None
            else (scale / 1000, 0.0, 0.0, scale / 1000, 0.0, 0.0)
        )
        if (
            math.isclose(a, 1.0, rel_tol=1e-6)
            and math.isclose(d, 1.0, rel_tol=1e-6)
            and not (b or c or e or f)
        ):
            return coords
        out: list[float] = []
        for i in range(0, len(coords), 2):
            x, y = coords[i], coords[i + 1]
            out.append(a * x + c * y + e)
            out.append(b * x + d * y + f)
        return out

    def _run(self, glyph: _Glyph, code: bytes, private: _Private) -> None:
        """Run one charstring to its ``endchar``."""
        stack: list[float] = []
        calls: list[tuple[bytes, int]] = []
        transient: dict[int, float] = {}
        coords = glyph.coords
        gsubrs = self._gsubrs
        lsubrs = private.subrs
        stems = 0
        width_read = False
        pos = 0
        size = len(code)
        operators = glyph.operators

        while True:
            if pos >= size:
                # A subroutine may end without ``return``.
                if not calls:
                    raise FontError("charstring ends without endchar")
                code, pos = calls.pop()
                size = len(code)
                continue
            b0 = code[pos]
            pos += 1

            if b0 >= 32 or b0 == 28:
                value: float
                if 32 <= b0 <= 246:
                    value = b0 - 139
                elif b0 == 28:
                    if pos + 2 > size:
                        raise FontError("truncated charstring number")
                    value = int.from_bytes(code[pos : pos + 2], signed=True)
                    pos += 2
                elif b0 == 255:
                    if pos + 4 > size:
                        raise FontError("truncated charstring number")
                    value = int.from_bytes(code[pos : pos + 4], signed=True) / 65536
                    pos += 4
                else:
                    if pos >= size:
                        raise FontError("truncated charstring number")
                    if b0 <= 250:
                        value = (b0 - 247) * 256 + code[pos] + 108
                    else:
                        value = -(b0 - 251) * 256 - code[pos] - 108
                    pos += 1
                if len(stack) >= MAX_STACK:
                    raise FontError("charstring argument stack overflow")
                stack.append(value)
                continue

            operators += 1
            if operators > MAX_CHARSTRING_OPERATORS:
                raise FontError("charstring runs too many operators")
            if len(coords) > 2 * MAX_CFF_POINTS:
                raise FontError("glyph has too many points")
            n = len(stack)

            if b0 == 8:  # rrcurveto
                for i in range(0, n - 5, 6):
                    glyph.curve(*stack[i : i + 6])
            elif b0 == 5:  # rlineto
                for i in range(0, n - 1, 2):
                    glyph.line(stack[i], stack[i + 1])
            elif b0 in (6, 7):  # hlineto, vlineto
                horizontal = b0 == 6
                for value in stack:
                    if horizontal:
                        glyph.line(value, 0.0)
                    else:
                        glyph.line(0.0, value)
                    horizontal = not horizontal
            elif b0 in (30, 31):  # vhcurveto, hvcurveto
                horizontal = b0 == 31
                i = 0
                while n - i >= 4:
                    a, b, c, d = stack[i : i + 4]
                    i += 4
                    last = stack[i] if n - i == 1 else 0.0
                    if horizontal:
                        glyph.curve(a, 0.0, b, c, last, d)
                    else:
                        glyph.curve(0.0, a, b, c, d, last)
                    horizontal = not horizontal
            elif b0 == 10 or b0 == 29:  # callsubr, callgsubr
                subrs = lsubrs if b0 == 10 else gsubrs
                if not stack or subrs is None:
                    raise FontError("charstring calls a missing subroutine")
                if len(calls) >= MAX_SUBR_DEPTH:
                    raise FontError("charstring subroutines nest too deeply")
                number = int(stack.pop()) + _bias(len(subrs))
                calls.append((code, pos))
                code = subrs[number]
                pos = 0
                size = len(code)
                continue
            elif b0 == 11:  # return
                if not calls:
                    raise FontError("charstring returns outside a subroutine")
                code, pos = calls.pop()
                size = len(code)
                continue
            elif b0 in (1, 3, 18, 23, 19, 20):  # stems and masks
                # Before a mask, operands left on the stack are vertical stems.
                stems += n // 2
                width_read = True
                if b0 in (19, 20):
                    pos += (stems + 7) // 8
                    if pos > size:
                        raise FontError("truncated hint mask")
            elif b0 == 21:  # rmoveto
                if n < 2:
                    raise FontError("rmoveto needs two operands")
                # An extra first operand of the first such operator is the width.
                glyph.move(stack[-2], stack[-1])
                width_read = True
            elif b0 in (22, 4):  # hmoveto, vmoveto
                if not n:
                    raise FontError("moveto needs an operand")
                if b0 == 22:
                    glyph.move(stack[-1], 0.0)
                else:
                    glyph.move(0.0, stack[-1])
                width_read = True
            elif b0 == 14:  # endchar
                if n - (not width_read and n in (1, 5)) >= 4:
                    adx, ady, base, accent = stack[-4:]
                    glyph.accent = (adx, ady, int(base), int(accent))
                glyph.operators = operators
                return
            elif b0 == 24:  # rcurveline
                if n < 8:
                    raise FontError("rcurveline needs eight operands")
                i = 0
                while n - i >= 8:
                    glyph.curve(*stack[i : i + 6])
                    i += 6
                glyph.line(stack[i], stack[i + 1])
            elif b0 == 25:  # rlinecurve
                if n < 8:
                    raise FontError("rlinecurve needs eight operands")
                i = 0
                while n - i >= 8:
                    glyph.line(stack[i], stack[i + 1])
                    i += 2
                glyph.curve(*stack[i : i + 6])
            elif b0 in (26, 27):  # vvcurveto, hhcurveto
                i = n % 4
                extra = stack[0] if i == 1 else 0.0
                while n - i >= 4:
                    a, b, c, d = stack[i : i + 4]
                    if b0 == 26:
                        glyph.curve(extra, a, b, c, 0.0, d)
                    else:
                        glyph.curve(a, extra, b, c, d, 0.0)
                    extra = 0.0
                    i += 4
            elif b0 == 12:
                if pos >= size:
                    raise FontError("truncated charstring operator")
                b1 = code[pos]
                pos += 1
                if b1 == 0:  # dotsection, deprecated
                    stack.clear()
                elif 34 <= b1 <= 37:
                    _flex(glyph, b1, stack)
                    stack.clear()
                else:
                    _arithmetic(b1, stack, transient)
                continue
            else:
                raise FontError(f"reserved charstring operator {b0}")
            stack.clear()


def _flex(glyph: _Glyph, op: int, s: list[float]) -> None:
    """The four flex operators, always drawn as their two curves."""
    if len(s) < (7, 13, 9, 11)[op - 34]:
        raise FontError("flex operator needs more operands")
    start_x, start_y = glyph.x, glyph.y
    if op == 34:  # hflex
        glyph.curve(s[0], 0.0, s[1], s[2], s[3], 0.0)
        glyph.curve(s[4], 0.0, s[5], -s[2], s[6], 0.0)
    elif op == 35:  # flex
        glyph.curve(*s[0:6])
        glyph.curve(*s[6:12])
    elif op == 36:  # hflex1
        glyph.curve(s[0], s[1], s[2], s[3], s[4], 0.0)
        glyph.curve(s[5], 0.0, s[6], s[7], s[8], -(s[1] + s[3] + s[7]))
    else:  # flex1
        dx = s[0] + s[2] + s[4] + s[6] + s[8]
        dy = s[1] + s[3] + s[5] + s[7] + s[9]
        glyph.curve(*s[0:6])
        x = glyph.x + s[6] + s[8]
        y = glyph.y + s[7] + s[9]
        if abs(dx) > abs(dy):
            end_x, end_y = x + s[10], start_y
        else:
            end_x, end_y = start_x, y + s[10]
        glyph.curve(s[6], s[7], s[8], s[9], end_x - x, end_y - y)


def _arithmetic(op: int, stack: list[float], transient: dict[int, float]) -> None:
    """Arithmetic, storage and conditional operators; they keep the stack."""

    def pop() -> float:
        if not stack:
            raise FontError("charstring argument stack underflow")
        return stack.pop()

    def slot() -> int:
        index = int(pop())
        if not 0 <= index < MAX_TRANSIENT:
            raise FontError("charstring transient index out of range")
        return index

    if op in (3, 4, 10, 11, 12, 15, 24):
        b, a = pop(), pop()
        if op == 3:
            value = float(bool(a and b))
        elif op == 4:
            value = float(bool(a or b))
        elif op == 10:
            value = a + b
        elif op == 11:
            value = a - b
        elif op == 12:
            if not b:
                raise FontError("charstring divides by zero")
            value = a / b
        elif op == 15:
            value = float(a == b)
        else:
            value = a * b
    elif op == 5:
        value = float(not pop())
    elif op == 9:
        value = abs(pop())
    elif op == 14:
        value = -pop()
    elif op == 18:  # drop
        pop()
        return
    elif op == 20:  # put
        index = slot()
        transient[index] = pop()
        return
    elif op == 21:  # get
        value = transient.get(slot(), 0.0)
    elif op == 22:  # ifelse
        v2, v1, s2, s1 = pop(), pop(), pop(), pop()
        value = s1 if v1 <= v2 else s2
    elif op == 23:  # random, fixed so that output is reproducible
        value = 0.5
    elif op == 26:
        a = pop()
        if a < 0:
            raise FontError("charstring square root of a negative number")
        value = math.sqrt(a)
    elif op == 27:  # dup
        value = pop()
        stack.append(value)
    elif op == 28:  # exch
        b, a = pop(), pop()
        stack.append(b)
        value = a
    elif op == 29:  # index
        i = max(int(pop()), 0)
        if i >= len(stack):
            raise FontError("charstring argument stack underflow")
        value = stack[-1 - i]
    elif op == 30:  # roll
        shift, count = int(pop()), int(pop())
        if not 0 <= count <= len(stack):
            raise FontError("charstring roll out of range")
        if count:
            shift %= count
            part = stack[-count:]
            stack[-count:] = part[-shift:] + part[:-shift] if shift else part
        return
    else:
        raise FontError(f"reserved charstring operator 12 {op}")
    if not -MAX_COORDINATE <= value <= MAX_COORDINATE:
        raise FontError("charstring number out of range")
    if len(stack) >= MAX_STACK:
        raise FontError("charstring argument stack overflow")
    stack.append(value)
