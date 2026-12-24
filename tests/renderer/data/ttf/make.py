"""Test-only TrueType (.ttf / .ttc) font builder (step 6g).

Generates valid in-memory TrueType fonts and collections for tests and
benchmarks without checking binary font files into the repository.
"""

# No ``from __future__ import annotations`` here: the tests load this file
# with ``spec_from_file_location`` without adding it to ``sys.modules``, and
# on Python 3.11 to 3.14 ``dataclass`` looks string annotations up in
# ``sys.modules[cls.__module__]``, which fails at collection.

import struct
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class EmptyGlyph:
    advance_width: int
    lsb: int = 0


@dataclass(frozen=True)
class SimpleGlyph:
    """Contours of ``(x, y, on_curve)`` points."""

    contours: Sequence[Sequence[tuple[int, int, bool]]]
    advance_width: int
    lsb: int | None = None


@dataclass(frozen=True)
class CompositeComponent:
    glyph_id: int
    dx: int = 0
    dy: int = 0
    scale: tuple[float, float, float, float] | None = None
    flags_extra: int = 0
    anchor: tuple[int, int] | None = None


@dataclass(frozen=True)
class CompositeGlyph:
    components: Sequence[CompositeComponent]
    advance_width: int
    lsb: int = 0
    bbox: tuple[int, int, int, int] = (0, 0, 800, 800)


GlyphDef = EmptyGlyph | SimpleGlyph | CompositeGlyph


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + b"\x00" * (4 - rem)


def _encode_simple_glyph(g: SimpleGlyph) -> tuple[bytes, int]:
    if not g.contours:
        return b"", 0
    xs: list[int] = []
    ys: list[int] = []
    flags: list[int] = []
    end_pts: list[int] = []
    idx = -1
    for contour in g.contours:
        for x, y, on in contour:
            xs.append(x)
            ys.append(y)
            flags.append(1 if on else 0)
            idx += 1
        end_pts.append(idx)

    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)

    dx_bytes = bytearray()
    dy_bytes = bytearray()
    px = py = 0
    for i in range(len(xs)):
        dx = xs[i] - px
        dy = ys[i] - py
        px, py = xs[i], ys[i]
        flag = flags[i]
        if dx == 0:
            flag |= 0x10
        elif -255 <= dx <= 255:
            flag |= 0x02 | (0x10 if dx > 0 else 0)
            dx_bytes.append(abs(dx))
        else:
            dx_bytes += struct.pack(">h", dx)
        if dy == 0:
            flag |= 0x20
        elif -255 <= dy <= 255:
            flag |= 0x04 | (0x20 if dy > 0 else 0)
            dy_bytes.append(abs(dy))
        else:
            dy_bytes += struct.pack(">h", dy)
        flags[i] = flag

    out = bytearray()
    out += struct.pack(">5h", len(g.contours), xmin, ymin, xmax, ymax)
    out += struct.pack(f">{len(end_pts)}H", *end_pts)
    out += struct.pack(">H", 0)  # instructionLength = 0
    out += bytes(flags)
    out += dx_bytes
    out += dy_bytes
    if len(out) % 2:
        out.append(0)
    lsb = xmin if g.lsb is None else g.lsb
    return bytes(out), lsb


def _encode_composite_glyph(g: CompositeGlyph) -> tuple[bytes, int]:
    out = bytearray()
    xmin, ymin, xmax, ymax = g.bbox
    out += struct.pack(">5h", -1, xmin, ymin, xmax, ymax)
    n = len(g.components)
    for i, comp in enumerate(g.components):
        flags = comp.flags_extra
        if i < n - 1:
            flags |= 0x0020  # MORE_COMPONENTS
        if comp.anchor is None:
            flags |= 0x0002  # ARGS_ARE_XY_VALUES
            a1, a2 = comp.dx, comp.dy
            use_words = not (-128 <= a1 <= 127 and -128 <= a2 <= 127)
        else:
            a1, a2 = comp.anchor
            use_words = a1 > 255 or a2 > 255
        if use_words:
            flags |= 0x0001

        s = comp.scale
        if s is not None:
            xx, xy, yx, yy = s
            if xy == 0.0 and yx == 0.0:
                if xx == yy:
                    flags |= 0x0008  # WE_HAVE_A_SCALE
                else:
                    flags |= 0x0040  # WE_HAVE_AN_X_AND_Y_SCALE
            else:
                flags |= 0x0080  # WE_HAVE_A_TWO_BY_TWO

        out += struct.pack(">HH", flags, comp.glyph_id)
        if comp.anchor is None:
            out += struct.pack(">hh" if use_words else ">bb", a1, a2)
        else:
            out += struct.pack(">HH" if use_words else ">BB", a1, a2)

        if flags & 0x0008:
            out += struct.pack(">h", round(s[0] * 16384))  # type: ignore[index]
        elif flags & 0x0040:
            out += struct.pack(">hh", round(s[0] * 16384), round(s[3] * 16384))  # type: ignore[index]
        elif flags & 0x0080:
            out += struct.pack(
                ">4h",
                round(s[0] * 16384),  # type: ignore[index]
                round(s[1] * 16384),  # type: ignore[index]
                round(s[2] * 16384),  # type: ignore[index]
                round(s[3] * 16384),  # type: ignore[index]
            )
    if len(out) % 2:
        out.append(0)
    return bytes(out), g.lsb


def build_cmap_format0(mapping: dict[int, int]) -> bytes:
    arr = bytearray(256)
    for cp, gid in mapping.items():
        if 0 <= cp < 256:
            arr[cp] = gid & 0xFF
    return struct.pack(">HHH", 0, 262, 0) + bytes(arr)


def build_cmap_format4(mapping: dict[int, int]) -> bytes:
    bmp = sorted((cp, gid) for cp, gid in mapping.items() if 0 <= cp <= 0xFFFE)
    # Build contiguous runs where gid increments with cp
    runs: list[tuple[int, int, int]] = []
    for cp, gid in bmp:
        if runs and cp == runs[-1][1] + 1 and gid == runs[-1][2] + (cp - runs[-1][0]):
            s, _, sg = runs[-1]
            runs[-1] = (s, cp, sg)
        else:
            runs.append((cp, cp, gid))
    runs.append((0xFFFF, 0xFFFF, 0))
    seg_count = len(runs)
    seg_x2 = seg_count * 2
    ends = [r[1] for r in runs]
    starts = [r[0] for r in runs]
    deltas = [((r[2] - r[0]) & 0xFFFF) for r in runs]
    # Convert unsigned delta to signed int16
    deltas_s = [d - 0x10000 if d >= 0x8000 else d for d in deltas]
    deltas_s[-1] = 1  # 0xFFFF + 1 -> 0
    ranges = [0] * seg_count
    length = 16 + 8 * seg_count
    out = bytearray()
    out += struct.pack(">7H", 4, length, 0, seg_x2, 2, 0, 0)
    out += struct.pack(f">{seg_count}H", *ends)
    out += struct.pack(">H", 0)
    out += struct.pack(f">{seg_count}H", *starts)
    out += struct.pack(f">{seg_count}h", *deltas_s)
    out += struct.pack(f">{seg_count}H", *ranges)
    return bytes(out)


def build_cmap_format6(first_code: int, glyphs: Sequence[int]) -> bytes:
    length = 10 + 2 * len(glyphs)
    return struct.pack(">5H", 6, length, 0, first_code, len(glyphs)) + struct.pack(
        f">{len(glyphs)}H", *glyphs
    )


def build_cmap_format12(groups: Sequence[tuple[int, int, int]]) -> bytes:
    length = 16 + 12 * len(groups)
    out = bytearray(struct.pack(">HHIII", 12, 0, length, 0, len(groups)))
    pack = struct.Struct(">III").pack
    for s, e, g in groups:
        out += pack(s, e, g)
    return bytes(out)


def build_cmap_table(subtables: Sequence[tuple[int, int, bytes]]) -> bytes:
    n = len(subtables)
    header_size = 4 + n * 8
    out = bytearray(struct.pack(">HH", 0, n))
    body = bytearray()
    for plat, enc, sub in subtables:
        out += struct.pack(">HHI", plat, enc, header_size + len(body))
        body += sub
    return bytes(out) + bytes(body)


def build_kern_format0(pairs: dict[tuple[int, int], int]) -> bytes:
    sorted_pairs = sorted(pairs.items())
    n = len(sorted_pairs)
    sub_len = 14 + n * 6
    out = bytearray(struct.pack(">HHHHHHH", 0, 1, 0, sub_len, 1, n, 0))
    out += struct.pack(">HH", 0, 0)
    for (l, r), val in sorted_pairs:
        out += struct.pack(">HHh", l, r, val)
    return bytes(out)


def build_name_table(family: str, subfamily: str) -> bytes:
    records = [(1, family.encode("utf-16-be")), (2, subfamily.encode("utf-16-be"))]
    out = bytearray(struct.pack(">HHH", 0, len(records), 6 + 12 * len(records)))
    strings = bytearray()
    for name_id, raw in records:
        out += struct.pack(">6H", 3, 1, 0x0409, name_id, len(raw), len(strings))
        strings += raw
    return bytes(out) + bytes(strings)


def build_os2_table(
    *,
    typo_ascender: int = 800,
    typo_descender: int = -200,
    typo_line_gap: int = 100,
    use_typo_metrics: bool = True,
    win_ascent: int = 850,
    win_descent: int = 250,
    weight: int = 400,
    width: int = 5,
    x_height: int = 500,
    cap_height: int = 700,
) -> bytes:
    fs_sel = 0x0040 | (0x0080 if use_typo_metrics else 0)
    out = bytearray(96)
    struct.pack_into(">HhHHH", out, 0, 4, 500, weight, width, 0)
    out[58:62] = b"TEST"
    struct.pack_into(">HHH", out, 62, fs_sel, 32, 0xFFFF)
    struct.pack_into(
        ">3h2H",
        out,
        68,
        typo_ascender,
        typo_descender,
        typo_line_gap,
        win_ascent,
        win_descent,
    )
    struct.pack_into(">hh", out, 86, x_height, cap_height)
    return bytes(out)


def build_post_table(
    *,
    italic_angle: float = 0.0,
    underline_position: int = -100,
    underline_thickness: int = 50,
    is_fixed_pitch: bool = False,
) -> bytes:
    return struct.pack(
        ">Ii2h5I",
        0x00030000,
        round(italic_angle * 65536),
        underline_position,
        underline_thickness,
        1 if is_fixed_pitch else 0,
        0,
        0,
        0,
        0,
    )


def pack_sfnt(
    tables: dict[str, bytes], sfnt_version: bytes = b"\x00\x01\x00\x00"
) -> bytes:
    tags = sorted(tables)
    n = len(tags)
    dir_size = 12 + n * 16
    offset = dir_size
    records = bytearray()
    body = bytearray()
    for tag in tags:
        raw = tables[tag]
        records += struct.pack(">4sIII", tag.encode("latin-1"), 0, offset, len(raw))
        padded = _pad4(raw)
        body += padded
        offset += len(padded)
    header = struct.pack(">4sHHHH", sfnt_version, n, 16, 0, 0)
    return header + bytes(records) + bytes(body)


def build_ttf(
    glyphs: Sequence[GlyphDef],
    cmap_mapping: dict[int, int] | None = None,
    *,
    units_per_em: int = 1000,
    ascender: int = 800,
    descender: int = -200,
    line_gap: int = 100,
    os2: dict | None = None,
    post: dict | None = None,
    family: str = "TestSans",
    subfamily: str = "Regular",
    kern_pairs: dict[tuple[int, int], int] | None = None,
    loca_format: int = 0,
    sfnt_version: bytes = b"\x00\x01\x00\x00",
    cmap_format: int = 4,
    cmap_table: bytes | None = None,
    extra_tables: dict[str, bytes] | None = None,
) -> bytes:
    """Build a complete TrueType sfnt font in memory."""
    num_glyphs = len(glyphs)
    glyf_buf = bytearray()
    offsets: list[int] = [0]
    hmtx_buf = bytearray()

    for g in glyphs:
        if isinstance(g, EmptyGlyph):
            raw, lsb = b"", g.lsb
        elif isinstance(g, SimpleGlyph):
            raw, lsb = _encode_simple_glyph(g)
        else:
            raw, lsb = _encode_composite_glyph(g)
        glyf_buf += raw
        offsets.append(len(glyf_buf))
        hmtx_buf += struct.pack(">Hh", g.advance_width, lsb)

    if loca_format == 0:
        loca_buf = struct.pack(f">{len(offsets)}H", *(o // 2 for o in offsets))
    else:
        loca_buf = struct.pack(f">{len(offsets)}I", *offsets)

    head_buf = bytearray(54)
    struct.pack_into(
        ">HHiIIHH", head_buf, 0, 1, 0, 0x00010000, 0, 0x5F0F3CF5, 0, units_per_em
    )
    struct.pack_into(
        ">4hHHhhh", head_buf, 36, 0, descender, 1000, ascender, 0, 8, 2, loca_format, 0
    )

    hhea_buf = struct.pack(
        ">HHhhhH6h4hhH",
        1,
        0,
        ascender,
        descender,
        line_gap,
        1000,
        0,
        0,
        1000,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        num_glyphs,
    )

    maxp_buf = bytearray(32)
    struct.pack_into(">IH", maxp_buf, 0, 0x00010000, num_glyphs)

    if cmap_table is None:
        mapping = cmap_mapping or {}
        if cmap_format == 0:
            sub = build_cmap_format0(mapping)
            cmap_table = build_cmap_table([(1, 0, sub)])
        elif cmap_format == 6:
            first = min(mapping) if mapping else 0
            last = max(mapping) if mapping else 0
            arr = [mapping.get(cp, 0) for cp in range(first, last + 1)]
            sub = build_cmap_format6(first, arr)
            cmap_table = build_cmap_table([(0, 3, sub)])
        elif cmap_format == 12:
            groups = [(cp, cp, gid) for cp, gid in sorted(mapping.items())]
            sub = build_cmap_format12(groups)
            cmap_table = build_cmap_table([(3, 10, sub)])
        else:
            sub = build_cmap_format4(mapping)
            cmap_table = build_cmap_table([(3, 1, sub)])

    tables: dict[str, bytes] = {
        "head": bytes(head_buf),
        "hhea": hhea_buf,
        "maxp": bytes(maxp_buf),
        "hmtx": bytes(hmtx_buf),
        "loca": loca_buf,
        "glyf": bytes(glyf_buf),
        "cmap": cmap_table,
        "name": build_name_table(family, subfamily),
        "post": build_post_table(**(post or {})),
        "OS/2": build_os2_table(**(os2 or {})),
    }
    if kern_pairs:
        tables["kern"] = build_kern_format0(kern_pairs)
    if extra_tables:
        tables.update(extra_tables)
    return pack_sfnt(tables, sfnt_version=sfnt_version)


def build_ttc(fonts: Sequence[bytes], version: int = 1) -> bytes:
    """Bundle multiple sfnt byte strings into a ``ttcf`` TrueType collection."""
    n = len(fonts)
    header_size = 12 + n * 4
    offsets: list[int] = []
    body = bytearray()
    cur = header_size
    for sfnt in fonts:
        offsets.append(cur)
        # Shift table record offsets inside the sfnt by ``cur``!
        num_tables = struct.unpack_from(">H", sfnt, 4)[0]
        patched = bytearray(sfnt)
        for i in range(num_tables):
            rec_off = 12 + i * 16 + 8
            tbl_off = struct.unpack_from(">I", patched, rec_off)[0]
            struct.pack_into(">I", patched, rec_off, tbl_off + cur)
        body += patched
        cur += len(patched)
    header = struct.pack(">4sHHI", b"ttcf", version, 0, n) + struct.pack(
        f">{n}I", *offsets
    )
    return header + bytes(body)


def make_sample_font(*, loca_format: int = 0, use_typo_metrics: bool = True) -> bytes:
    """Return a clean sample font covering ASCII, curves, composites, and kerning."""
    # Glyph 0: .notdef hollow box
    notdef = SimpleGlyph(
        contours=[
            [(50, 0, True), (50, 700, True), (450, 700, True), (450, 0, True)],
            [(100, 50, True), (400, 50, True), (400, 650, True), (100, 650, True)],
        ],
        advance_width=500,
    )
    # Glyph 1: space
    space = EmptyGlyph(advance_width=280)
    # Glyph 2: 'A' (triangle with inner hole)
    glyph_a = SimpleGlyph(
        contours=[
            [
                (50, 0, True),
                (300, 720, True),
                (380, 720, True),
                (630, 0, True),
                (540, 0, True),
                (460, 220, True),
                (220, 220, True),
                (140, 0, True),
            ],
            [(250, 300, True), (430, 300, True), (340, 580, True)],
        ],
        advance_width=680,
    )
    # Glyph 3: 'V'
    glyph_v = SimpleGlyph(
        contours=[
            [
                (40, 720, True),
                (130, 720, True),
                (340, 120, True),
                (550, 720, True),
                (640, 720, True),
                (380, 0, True),
                (300, 0, True),
            ],
        ],
        advance_width=680,
    )
    # Glyph 4: 'O' (off-curve quadratic diamond/oval)
    glyph_o = SimpleGlyph(
        contours=[
            [
                (340, 720, True),
                (620, 720, False),
                (620, 360, True),
                (620, 0, False),
                (340, 0, True),
                (60, 0, False),
                (60, 360, True),
                (60, 720, False),
            ],
            [
                (340, 620, True),
                (160, 620, False),
                (160, 360, True),
                (160, 100, False),
                (340, 100, True),
                (520, 100, False),
                (520, 360, True),
                (520, 620, False),
            ],
        ],
        advance_width=680,
    )
    # Glyph 5: 'x'
    glyph_x = SimpleGlyph(
        contours=[
            [
                (60, 0, True),
                (240, 260, True),
                (70, 500, True),
                (170, 500, True),
                (290, 320, True),
                (410, 500, True),
                (510, 500, True),
                (340, 260, True),
                (520, 0, True),
                (420, 0, True),
                (290, 190, True),
                (160, 0, True),
            ],
        ],
        advance_width=580,
    )
    # Glyph 6: 'g' (has descender below baseline)
    glyph_g = SimpleGlyph(
        contours=[
            [
                (100, 500, True),
                (480, 500, True),
                (480, -180, True),
                (120, -180, True),
                (120, -100, True),
                (400, -100, True),
                (400, 100, True),
                (100, 100, True),
            ],
            [(180, 420, True), (400, 420, True), (400, 180, True), (180, 180, True)],
        ],
        advance_width=580,
    )
    # Glyph 7: acute accent
    accent = SimpleGlyph(
        contours=[
            [(240, 760, True), (360, 880, True), (420, 840, True), (290, 750, True)]
        ],
        advance_width=0,
    )
    # Glyph 8: composite 'Á' (U+00C1) = A + accent
    glyph_a_acute = CompositeGlyph(
        components=[
            CompositeComponent(glyph_id=2, dx=0, dy=0),
            CompositeComponent(glyph_id=7, dx=20, dy=0),
        ],
        advance_width=680,
        lsb=50,
    )
    # Generic box glyph 9 for other printable ASCII letters
    box = SimpleGlyph(
        contours=[[(60, 0, True), (60, 680, True), (500, 680, True), (500, 0, True)]],
        advance_width=560,
    )

    glyphs = [
        notdef,
        space,
        glyph_a,
        glyph_v,
        glyph_o,
        glyph_x,
        glyph_g,
        accent,
        glyph_a_acute,
        box,
    ]
    cmap: dict[int, int] = {
        0x20: 1,
        ord("A"): 2,
        ord("V"): 3,
        ord("O"): 4,
        ord("x"): 5,
        ord("g"): 6,
        0x00C1: 8,
    }
    for cp in range(0x21, 0x7F):
        cmap.setdefault(cp, 9)

    return build_ttf(
        glyphs,
        cmap,
        loca_format=loca_format,
        os2={"use_typo_metrics": use_typo_metrics},
        kern_pairs={(2, 3): -80},  # AV kerning
        extra_tables={
            "GPOS": b"\x00\x01\x00\x00",
            "GSUB": b"\x00\x01\x00\x00",
            "prep": b"\xb0\x00",
        },
    )


# CFF version 1 and Type 2 charstrings (step 6h-4).

CS_OPERATORS = {
    "hstem": 1, "vstem": 3, "vmoveto": 4, "rlineto": 5, "hlineto": 6,
    "vlineto": 7, "rrcurveto": 8, "callsubr": 10, "return": 11, "endchar": 14,
    "hstemhm": 18, "hintmask": 19, "cntrmask": 20, "rmoveto": 21,
    "hmoveto": 22, "vstemhm": 23, "rcurveline": 24, "rlinecurve": 25,
    "vvcurveto": 26, "hhcurveto": 27, "callgsubr": 29, "vhcurveto": 30,
    "hvcurveto": 31, "and": (12, 3), "or": (12, 4), "not": (12, 5),
    "abs": (12, 9), "add": (12, 10), "sub": (12, 11), "div": (12, 12),
    "neg": (12, 14), "eq": (12, 15), "drop": (12, 18), "put": (12, 20),
    "get": (12, 21), "ifelse": (12, 22), "random": (12, 23), "mul": (12, 24),
    "sqrt": (12, 26), "dup": (12, 27), "exch": (12, 28), "index": (12, 29),
    "roll": (12, 30), "hflex": (12, 34), "flex": (12, 35), "hflex1": (12, 36),
    "flex1": (12, 37),
}  # fmt: skip


def charstring(*items: "int | float | str | bytes") -> bytes:
    """Encode numbers, operator names and raw bytes (hint masks)."""
    out = bytearray()
    for item in items:
        if isinstance(item, bytes):
            out += item
        elif isinstance(item, str):
            op = CS_OPERATORS[item]
            out += bytes(op) if isinstance(op, tuple) else bytes((op,))
        elif isinstance(item, float):
            out += struct.pack(">Bi", 255, round(item * 65536))
        elif -107 <= item <= 107:
            out.append(item + 139)
        elif 108 <= item <= 1131:
            out += bytes((247 + (item - 108) // 256, (item - 108) % 256))
        elif -1131 <= item <= -108:
            out += bytes((251 + (-item - 108) // 256, (-item - 108) % 256))
        else:
            out += struct.pack(">Bh", 28, item)
    return bytes(out)


def build_index(items: Sequence[bytes], off_size: "int | None" = None) -> bytes:
    if not items:
        return b"\x00\x00"
    offsets = [1]
    for item in items:
        offsets.append(offsets[-1] + len(item))
    if off_size is None:
        off_size = (offsets[-1].bit_length() + 7) // 8
    return (
        struct.pack(">HB", len(items), off_size)
        + b"".join(o.to_bytes(off_size, "big") for o in offsets)
        + b"".join(items)
    )


def dict_int(value: int) -> bytes:
    """A DICT integer in its five-byte form, so offsets have a fixed size."""
    return struct.pack(">Bi", 29, value)


def dict_real(text: str) -> bytes:
    nibbles = []
    i = 0
    while i < len(text):
        if text.startswith("E-", i):
            nibbles.append(12)
            i += 2
            continue
        nibbles.append("0123456789.E??-".index(text[i]))
        i += 1
    nibbles.append(15)
    if len(nibbles) % 2:
        nibbles.append(15)
    return b"\x1e" + bytes(
        a << 4 | b for a, b in zip(nibbles[::2], nibbles[1::2], strict=True)
    )


def build_cff(
    charstrings: Sequence[bytes],
    *,
    subrs: Sequence[bytes] = (),
    gsubrs: Sequence[bytes] = (),
    charset: "Sequence[int] | None" = None,
    charset_format: int = 0,
    font_matrix: "Sequence[str] | None" = None,
    off_size: "int | None" = None,
    fds: "Sequence[Sequence[bytes]] | None" = None,
    fd_matrix: "Sequence[str] | None" = None,
    fd_select: "bytes | None" = None,
) -> bytes:
    """Build a CFF table. ``charset`` holds the SIDs (or CIDs) of glyphs 1..

    ``fds`` makes it CID-keyed: one list of local subroutines per font DICT,
    with ``fd_select`` the raw FDSelect (every glyph in DICT 0 by default).
    """
    num_glyphs = len(charstrings)
    cid = fds is not None
    if charset is None:
        charset = range(1, num_glyphs)
    if charset_format == 0:
        charset_data = b"\x00" + struct.pack(f">{len(charset)}H", *charset)
    else:
        size = ">HB" if charset_format == 1 else ">HH"
        charset_data = bytes((charset_format,)) + b"".join(
            struct.pack(size, sid, 0) for sid in charset
        )
    if cid and fd_select is None:
        fd_select = build_fd_select3([(0, 0)], num_glyphs)
    elif not cid:
        fd_select = b""
    header = bytes((1, 0, 4, 4))
    names = build_index([b"Test"])
    strings = build_index([])
    global_subrs = build_index(gsubrs, off_size)
    glyph_index = build_index(charstrings, off_size)

    def matrix(values: "Sequence[str] | None") -> bytes:
        if values is None:
            return b""
        return b"".join(map(dict_real, values)) + bytes((12, 7))

    def private_block(local: Sequence[bytes]) -> "tuple[bytes, bytes]":
        if not local:
            return b"", b""
        return dict_int(6) + bytes((19,)), build_index(local, off_size)

    def top_dict(charset_at: int, glyphs_at: int, extra: bytes) -> bytes:
        ros = b""
        if cid:
            ros = dict_int(391) + dict_int(392) + dict_int(0) + bytes((12, 30))
        out = ros + dict_int(charset_at) + bytes((15,))
        out += dict_int(glyphs_at) + bytes((17,))
        return out + extra + matrix(font_matrix)

    def private_entry(size: int, at: int) -> bytes:
        return dict_int(size) + dict_int(at) + bytes((18,))

    def cid_entries(select_at: int, array_at: int) -> bytes:
        return (
            dict_int(array_at) + bytes((12, 36)) + dict_int(select_at) + bytes((12, 37))
        )

    empty = cid_entries(0, 0) if cid else private_entry(0, 0)
    start = (
        len(header)
        + len(names)
        + len(build_index([top_dict(0, 0, empty)]))
        + len(strings)
        + len(global_subrs)
    )
    select_at = start + len(charset_data)
    glyphs_at = select_at + len(fd_select)
    at = glyphs_at + len(glyph_index)
    blocks = [private_block(local) for local in (fds if cid else [subrs])]
    if not cid:
        private, local_subrs = blocks[0]
        extra = private_entry(len(private), at)
        tail = private + local_subrs
    else:

        def font_dict(size: int, offset: int) -> bytes:
            return private_entry(size, offset) + matrix(fd_matrix)

        fd_array_size = len(build_index([font_dict(0, 0) for _ in blocks]))
        offset = at + fd_array_size
        dicts = []
        for private, local_subrs in blocks:
            dicts.append(font_dict(len(private), offset))
            offset += len(private) + len(local_subrs)
        extra = cid_entries(select_at, at)
        tail = build_index(dicts) + b"".join(p + q for p, q in blocks)
    return b"".join(
        (
            header,
            names,
            build_index([top_dict(start, glyphs_at, extra)]),
            strings,
            global_subrs,
            charset_data,
            fd_select,
            glyph_index,
            tail,
        )
    )


def build_fd_select3(ranges: "Sequence[tuple[int, int]]", sentinel: int) -> bytes:
    """FDSelect format 3 from ``(first_glyph, font_dict)`` pairs."""
    out = struct.pack(">BH", 3, len(ranges))
    out += b"".join(struct.pack(">HB", first, fd) for first, fd in ranges)
    return out + struct.pack(">H", sentinel)


def build_otf(
    cff: bytes,
    advances: Sequence[int],
    cmap_mapping: "dict[int, int] | None" = None,
    *,
    units_per_em: int = 1000,
    family: str = "TestCFF",
    subfamily: str = "Regular",
    os2: "dict | None" = None,
    kern_pairs: "dict[tuple[int, int], int] | None" = None,
    cmap_table: "bytes | None" = None,
) -> bytes:
    """Wrap a CFF table in an ``OTTO`` sfnt with ``maxp`` version 0.5."""
    ttf = build_ttf(
        [EmptyGlyph(advance) for advance in advances],
        cmap_mapping,
        units_per_em=units_per_em,
        family=family,
        subfamily=subfamily,
        os2=os2,
        kern_pairs=kern_pairs,
        cmap_table=cmap_table,
    )
    tables = {}
    for i in range(struct.unpack_from(">H", ttf, 4)[0]):
        tag, _, offset, length = struct.unpack_from(">4sIII", ttf, 12 + i * 16)
        tables[tag.decode("latin-1")] = ttf[offset : offset + length]
    del tables["glyf"], tables["loca"]
    tables["maxp"] = struct.pack(">IH", 0x00005000, len(advances))
    tables["CFF "] = cff
    return pack_sfnt(tables, sfnt_version=b"OTTO")


def box_charstring(x0: int, y0: int, x1: int, y1: int, *width: int) -> bytes:
    """A rectangle, wound counter-clockwise as CFF outer contours are."""
    return charstring(
        *width, x0, y0, "rmoveto", x1 - x0, y1 - y0, x0 - x1, "hlineto", "endchar"
    )


def make_sample_cff_font(**cff_options) -> bytes:
    """``.notdef``, space, ``A`` (lines), ``O`` (curves) and ``x``."""
    # fmt: off
    glyphs = [
        box_charstring(50, 0, 450, 700),
        charstring("endchar"),
        charstring(
            50,
            0,
            "rmoveto",
            250,
            700,
            "rlineto",
            80,
            0,
            "rlineto",
            250,
            -700,
            "rlineto",
            "endchar",
        ),
        charstring(
            340,
            720,
            "rmoveto",
            -160,
            0,
            -120,
            -160,
            0,
            -200,
            "rrcurveto",
            0,
            -200,
            120,
            -160,
            160,
            0,
            "rrcurveto",
            160,
            0,
            120,
            160,
            0,
            200,
            "rrcurveto",
            0,
            200,
            -120,
            160,
            -160,
            0,
            "rrcurveto",
            "endchar",
        ),
        box_charstring(60, 0, 520, 500),
    ]
    # fmt: on
    return build_otf(
        build_cff(glyphs, **cff_options),
        [500, 280, 680, 680, 580],
        {0x20: 1, ord("A"): 2, ord("O"): 3, ord("x"): 4},
        kern_pairs={(2, 3): -80},
    )
