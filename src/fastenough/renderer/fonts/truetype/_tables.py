"""Sfnt container and core OpenType table parsers (step 6g, ADR 0028).

Parses untrusted TrueType bytes safely: every offset, length, count, and
string encoding is checked against its table and file bounds, raising
:class:`FontError` (a ``ValueError``) instead of ``IndexError``,
``struct.error``, or unbounded work.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastenough.utils.progress import _Work

_SFNT_TTF = b"\x00\x01\x00\x00"
_SFNT_TRUE = b"true"
_SFNT_OTTO = b"OTTO"
_SFNT_TTCF = b"ttcf"
_HEAD_MAGIC = 0x5F0F3CF5

_REQUIRED_TABLES = ("head", "hhea", "maxp", "hmtx", "cmap")
_GLYF_TABLES = ("loca", "glyf")

_U16 = struct.Struct(">H")
_I16 = struct.Struct(">h")
_U32 = struct.Struct(">I")
_I32 = struct.Struct(">i")
_TABLE_REC = struct.Struct(">4sIII")
_HHEA_STRUCT = struct.Struct(">HHhhhH6h4hhH")
_MAXP_HEADER = struct.Struct(">IH")
_NAME_REC = struct.Struct(">6H")
_POST_HEADER = struct.Struct(">Ii2hI")
_KERN_PAIR = struct.Struct(">HHh")


class FontError(ValueError):
    """Raised when a font file is malformed, truncated, or unsupported."""


@dataclass(frozen=True, slots=True)
class HeadTable:
    units_per_em: int
    x_min: int
    y_min: int
    x_max: int
    y_max: int
    mac_style: int
    index_to_loc_format: int


@dataclass(frozen=True, slots=True)
class HheaTable:
    ascender: int
    descender: int
    line_gap: int
    advance_width_max: int
    number_of_h_metrics: int


@dataclass(frozen=True, slots=True)
class Os2Table:
    version: int
    weight_class: int
    width_class: int
    fs_selection: int
    typo_ascender: int
    typo_descender: int
    typo_line_gap: int
    win_ascent: int
    win_descent: int
    x_height: int | None
    cap_height: int | None

    @property
    def use_typo_metrics(self) -> bool:
        return bool(self.fs_selection & 0x0080)


@dataclass(frozen=True, slots=True)
class PostTable:
    italic_angle: float
    underline_position: int
    underline_thickness: int
    is_fixed_pitch: bool


@dataclass(frozen=True, slots=True)
class NameTable:
    family: str
    subfamily: str


def _u16(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise FontError("unexpected end of font data")
    return _U16.unpack_from(data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise FontError("unexpected end of font data")
    return _U32.unpack_from(data, offset)[0]


def read_sfnt_tables(
    data: bytes, index: int = 0, work: _Work | None = None
) -> dict[str, bytes]:
    """Read table slices from an sfnt font or ``ttcf`` collection."""
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise FontError(f"font index must be a non-negative integer, got {index!r}")
    n = len(data)
    if n < 12:
        raise FontError("font data too short for sfnt header")

    magic = data[:4]
    sfnt_offset = 0
    if magic == _SFNT_TTCF:
        major = _u16(data, 4)
        if major not in (1, 2):
            raise FontError(f"unsupported ttcf major version {major}")
        num_fonts = _u32(data, 8)
        if num_fonts == 0 or num_fonts > (n - 12) // 4:
            raise FontError("invalid ttcf font count")
        if index >= num_fonts:
            raise FontError(f"font index {index} out of range (numFonts={num_fonts})")
        sfnt_offset = _u32(data, 12 + index * 4)
        if sfnt_offset + 12 > n:
            raise FontError("ttcf font offset out of bounds")
        magic = data[sfnt_offset : sfnt_offset + 4]
    elif index != 0:
        raise FontError(f"font index {index} out of range for single sfnt font")

    if magic not in (_SFNT_TTF, _SFNT_TRUE, _SFNT_OTTO):
        raise FontError(f"unsupported sfnt version {magic!r}")

    num_tables = _u16(data, sfnt_offset + 4)
    if num_tables == 0 or sfnt_offset + 12 + num_tables * 16 > n:
        raise FontError("invalid sfnt table directory")

    tables: dict[str, bytes] = {}
    pos = sfnt_offset + 12
    for _ in range(num_tables):
        if work is not None:
            work.tick()
        raw_tag, _checksum, offset, length = _TABLE_REC.unpack_from(data, pos)
        pos += 16
        if offset > n or length > n - offset:
            raise FontError(f"table {raw_tag!r} out of file bounds")
        tag = raw_tag.decode("latin-1")
        if tag in tables:
            raise FontError(f"duplicate table {tag!r}")
        tables[tag] = data[offset : offset + length]

    # ``OTTO`` promises CFF outlines; other flavours use ``glyf`` when present.
    cff = magic == _SFNT_OTTO or ("glyf" not in tables and "CFF " in tables)
    if "CFF2" in tables and "CFF " not in tables and "glyf" not in tables:
        raise FontError("CFF2 (variable) fonts are not supported")
    if cff:
        tables.pop("glyf", None)
    for req in _REQUIRED_TABLES + (("CFF ",) if cff else _GLYF_TABLES):
        if req not in tables:
            raise FontError(f"missing required table {req!r}")
    return tables


def parse_head(data: bytes) -> HeadTable:
    if len(data) < 54:
        raise FontError("head table too short")
    major, minor = struct.unpack_from(">HH", data, 0)
    magic = struct.unpack_from(">I", data, 12)[0]
    upem = struct.unpack_from(">H", data, 18)[0]
    x_min, y_min, x_max, y_max, mac_style = struct.unpack_from(">4hH", data, 36)
    loc_fmt, glyph_fmt = struct.unpack_from(">hh", data, 50)
    if major != 1 or minor != 0:
        raise FontError(f"unsupported head version {major}.{minor}")
    if magic != _HEAD_MAGIC:
        raise FontError(f"invalid head magic number {magic:#x}")
    if not 16 <= upem <= 16384:
        raise FontError(f"invalid unitsPerEm {upem}")
    if loc_fmt not in (0, 1):
        raise FontError(f"unsupported indexToLocFormat {loc_fmt}")
    if glyph_fmt != 0:
        raise FontError(f"unsupported glyphDataFormat {glyph_fmt}")
    return HeadTable(
        units_per_em=upem,
        x_min=x_min,
        y_min=y_min,
        x_max=x_max,
        y_max=y_max,
        mac_style=mac_style,
        index_to_loc_format=loc_fmt,
    )


def parse_maxp(data: bytes, *, cff: bool = False) -> int:
    if len(data) < _MAXP_HEADER.size:
        raise FontError("maxp table too short")
    version, num_glyphs = _MAXP_HEADER.unpack_from(data, 0)
    if version == 0x00005000:
        if not cff:
            raise FontError("maxp version 0.5 needs CFF outlines")
    elif version != 0x00010000:
        raise FontError(f"unsupported maxp version {version:#x}")
    elif len(data) < 32:
        raise FontError("maxp v1.0 table too short")
    if num_glyphs == 0:
        raise FontError("maxp numGlyphs must be >= 1")
    return num_glyphs


def parse_hhea(data: bytes, num_glyphs: int) -> HheaTable:
    if len(data) < _HHEA_STRUCT.size:
        raise FontError("hhea table too short")
    vals = _HHEA_STRUCT.unpack_from(data, 0)
    major, minor = vals[0], vals[1]
    if major != 1 or minor != 0:
        raise FontError(f"unsupported hhea version {major}.{minor}")
    metric_fmt = vals[16]
    if metric_fmt != 0:
        raise FontError(f"unsupported hhea metricDataFormat {metric_fmt}")
    num_hmetrics = vals[17]
    if not 1 <= num_hmetrics <= num_glyphs:
        raise FontError(
            f"invalid numberOfHMetrics {num_hmetrics} for numGlyphs={num_glyphs}"
        )
    return HheaTable(
        ascender=vals[2],
        descender=vals[3],
        line_gap=vals[4],
        advance_width_max=vals[5],
        number_of_h_metrics=num_hmetrics,
    )


def validate_hmtx(data: bytes, num_glyphs: int, num_hmetrics: int) -> None:
    needed = num_hmetrics * 4 + (num_glyphs - num_hmetrics) * 2
    if len(data) < needed:
        raise FontError("hmtx table truncated")


def validate_loca(data: bytes, num_glyphs: int, index_to_loc_format: int) -> None:
    entry = 2 if index_to_loc_format == 0 else 4
    needed = (num_glyphs + 1) * entry
    if len(data) < needed:
        raise FontError("loca table truncated")


def parse_os2(data: bytes) -> Os2Table:
    if len(data) < 78:
        raise FontError("OS/2 table too short")
    version, _xavg, weight_class, width_class = struct.unpack_from(">HhHH", data, 0)
    fs_selection = struct.unpack_from(">H", data, 62)[0]
    typo_ascender, typo_descender, typo_line_gap, win_ascent, win_descent = (
        struct.unpack_from(">3h2H", data, 68)
    )
    x_height: int | None = None
    cap_height: int | None = None
    if version >= 2 and len(data) >= 90:
        x_height, cap_height = struct.unpack_from(">hh", data, 86)
    return Os2Table(
        version=version,
        weight_class=weight_class,
        width_class=width_class,
        fs_selection=fs_selection,
        typo_ascender=typo_ascender,
        typo_descender=typo_descender,
        typo_line_gap=typo_line_gap,
        win_ascent=win_ascent,
        win_descent=win_descent,
        x_height=x_height,
        cap_height=cap_height,
    )


def parse_post(data: bytes) -> PostTable:
    if len(data) < _POST_HEADER.size:
        raise FontError("post table too short")
    _version, italic_fixed, underline_pos, underline_thick, fixed_pitch = (
        _POST_HEADER.unpack_from(data, 0)
    )
    return PostTable(
        italic_angle=italic_fixed / 65536.0,
        underline_position=underline_pos,
        underline_thickness=underline_thick,
        is_fixed_pitch=bool(fixed_pitch),
    )


def parse_name(data: bytes, work: _Work | None = None) -> NameTable:
    if len(data) < 6:
        raise FontError("name table too short")
    fmt, count, storage_offset = struct.unpack_from(">HHH", data, 0)
    if fmt not in (0, 1):
        raise FontError(f"unsupported name table format {fmt}")
    if 6 + count * 12 > len(data) or storage_offset > len(data):
        raise FontError("name table header out of bounds")

    best: dict[int, tuple[int, str]] = {}
    pos = 6
    for _ in range(count):
        if work is not None:
            work.tick()
        plat, enc, lang, name_id, length, str_off = _NAME_REC.unpack_from(data, pos)
        pos += 12
        start = storage_offset + str_off
        if start > len(data) or length > len(data) - start:
            raise FontError("name record string out of bounds")
        if name_id not in (1, 2):
            continue
        # Preference: Windows English (3, 1, 0x0409) > Windows Unicode (3, 1/10)
        # > Unicode (0, *) > Macintosh Roman (1, 0).
        if plat == 3 and enc in (1, 10):
            rank = 4 if lang == 0x0409 else 3
            encoding = "utf-16-be"
        elif plat == 0:
            rank = 2
            encoding = "utf-16-be"
        elif plat == 1 and enc == 0:
            rank = 1
            encoding = "mac_roman"
        else:
            continue
        prev = best.get(name_id)
        if prev is not None and prev[0] >= rank:
            continue
        raw = data[start : start + length]
        if encoding == "utf-16-be" and len(raw) % 2 != 0:
            raise FontError("odd byte length in UTF-16BE name record")
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError as exc:
            raise FontError(f"invalid encoding in name record: {exc}") from exc
        best[name_id] = (rank, text)

    return NameTable(
        family=best[1][1] if 1 in best else "",
        subfamily=best[2][1] if 2 in best else "",
    )


def parse_kern(data: bytes, work: _Work | None = None) -> dict[int, int]:
    """Parse format 0 horizontal kerning pairs into ``{(left << 16) | right: value}``."""
    n = len(data)
    if n < 4:
        raise FontError("kern table too short")
    version_u16 = _u16(data, 0)
    pairs: dict[int, int] = {}

    if version_u16 == 0:
        n_tables = _u16(data, 2)
        pos = 4
        for _ in range(n_tables):
            if pos + 6 > n:
                raise FontError("kern subtable header truncated")
            _sub_ver, sub_len, coverage = struct.unpack_from(">HHH", data, pos)
            if sub_len < 6 or sub_len > n - pos:
                raise FontError("kern subtable length out of bounds")
            sub_end = pos + sub_len
            sub_fmt = coverage >> 8
            is_horiz = bool(coverage & 0x0001)
            is_min = bool(coverage & 0x0002)
            is_cross = bool(coverage & 0x0004)
            is_override = bool(coverage & 0x0008)
            if sub_fmt == 0 and is_horiz and not is_min and not is_cross:
                _read_kern_format0(
                    data, pos + 6, sub_end, pairs, override=is_override, work=work
                )
            pos = sub_end
        return pairs

    version_u32 = _u32(data, 0)
    if version_u32 == 0x00010000:
        if n < 8:
            raise FontError("Apple kern table too short")
        n_tables = _u32(data, 4)
        if n_tables > (n - 8) // 8:
            raise FontError("Apple kern nTables out of bounds")
        pos = 8
        for _ in range(n_tables):
            if pos + 8 > n:
                raise FontError("Apple kern subtable header truncated")
            sub_len, coverage, _tuple_idx = struct.unpack_from(">IHH", data, pos)
            if sub_len < 8 or sub_len > n - pos:
                raise FontError("Apple kern subtable length out of bounds")
            sub_end = pos + sub_len
            sub_fmt = coverage & 0x00FF
            is_bad = bool(coverage & 0xE000)  # vertical, cross-stream, variation
            if sub_fmt == 0 and not is_bad:
                _read_kern_format0(
                    data, pos + 8, sub_end, pairs, override=False, work=work
                )
            pos = sub_end
        return pairs

    raise FontError(f"unsupported kern table version {version_u16}")


def _read_kern_format0(
    data: bytes,
    start: int,
    end: int,
    pairs: dict[int, int],
    *,
    override: bool,
    work: _Work | None,
) -> None:
    if start + 8 > end:
        raise FontError("kern format 0 header truncated")
    n_pairs = _u16(data, start)
    pos = start + 8
    if n_pairs > (end - pos) // 6:
        raise FontError("kern format 0 nPairs out of bounds")
    for _ in range(n_pairs):
        if work is not None:
            work.tick()
        left, right, value = _KERN_PAIR.unpack_from(data, pos)
        pos += 6
        key = (left << 16) | right
        if override or key not in pairs:
            pairs[key] = value
        else:
            pairs[key] += value
