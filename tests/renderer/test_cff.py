"""CFF outlines and Type 2 charstrings (step 6h-4)."""

from __future__ import annotations

import importlib.util
import struct
from pathlib import Path as FilePath

import pytest

from fastenough import dom
from fastenough.renderer import (
    DisplayList,
    DrawText,
    FontError,
    Page,
    RasterBackend,
    SystemFontSource,
    TrueTypeFont,
    TrueTypeMeasurer,
    VectorFont,
    parse_truetype,
)
from fastenough.renderer.geometry import Point
from fastenough.utils import progress
from fastenough.utils.progress import ProgressCancelled

_spec = importlib.util.spec_from_file_location(
    "_cff_make", FilePath(__file__).parent / "data" / "ttf" / "make.py"
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)
cs = _make.charstring


def _font(*glyphs: bytes, **options):
    """A font whose glyph 1 is the first charstring given."""
    charstrings = [cs("endchar"), *glyphs]
    units = options.pop("units_per_em", 1000)
    return parse_truetype(
        _make.build_otf(
            _make.build_cff(charstrings, **options),
            [500] * len(charstrings),
            units_per_em=units,
        )
    )


def _segments(*glyphs: bytes, **options):
    return list(_font(*glyphs, **options).glyph_path(1).segments())


def test_font_metrics_and_outlines() -> None:
    font = parse_truetype(_make.make_sample_cff_font())
    assert isinstance(font, TrueTypeFont)
    assert isinstance(font, VectorFont)
    assert font.family == "TestCFF"
    assert font.units_per_em == 1000
    assert font.advance_width(2) == 680
    assert font.kerning(2, 3) == -80
    assert font.glyph_bounds(1) is None
    assert font.glyph_bounds(2) == (50.0, 0.0, 630.0, 700.0)
    assert "C" in [letter for letter, _ in font.glyph_path(3).segments()]
    assert font.x_height == 500


@pytest.mark.parametrize("off_size", [1, 2, 3, 4])
def test_every_index_offset_size(off_size: int) -> None:
    font = parse_truetype(_make.make_sample_cff_font(off_size=off_size))
    assert font.glyph_bounds(2) == (50.0, 0.0, 630.0, 700.0)


def test_lines() -> None:
    assert _segments(cs(10, 20, "rmoveto", 30, 40, 50, "hlineto", "endchar")) == [
        ("M", (10.0, 20.0)),
        ("L", (40.0, 20.0)),
        ("L", (40.0, 60.0)),
        ("L", (90.0, 60.0)),
        ("Z", ()),
    ]
    assert _segments(cs(5, "vmoveto", 10, 20, "vlineto", "endchar"))[:3] == [
        ("M", (0.0, 5.0)),
        ("L", (0.0, 15.0)),
        ("L", (20.0, 15.0)),
    ]


def test_every_move_closes_the_contour() -> None:
    letters = [
        s[0]
        for s in _segments(
            cs(1, "hmoveto", 5, 5, "rlineto", 9, "hmoveto", 5, 5, "rlineto", "endchar")
        )
    ]
    assert letters == ["M", "L", "Z", "M", "L", "Z"]


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        (
            (1, 2, 3, 4, 5, 6, "rrcurveto"),
            [("C", (1, 2, 4, 6, 9, 12))],
        ),
        ((1, 2, 3, 4, "hhcurveto"), [("C", (1, 0, 3, 3, 7, 3))]),
        ((9, 1, 2, 3, 4, "hhcurveto"), [("C", (1, 9, 3, 12, 7, 12))]),
        ((1, 2, 3, 4, "vvcurveto"), [("C", (0, 1, 2, 4, 2, 8))]),
        ((9, 1, 2, 3, 4, "vvcurveto"), [("C", (9, 1, 11, 4, 11, 8))]),
        ((1, 2, 3, 4, "hvcurveto"), [("C", (1, 0, 3, 3, 3, 7))]),
        ((1, 2, 3, 4, 5, "vhcurveto"), [("C", (0, 1, 2, 4, 6, 9))]),
        (
            (1, 2, 3, 4, 1, 2, 3, 4, "hvcurveto"),
            [("C", (1, 0, 3, 3, 3, 7)), ("C", (3, 8, 5, 11, 9, 11))],
        ),
        (
            (1, 2, 3, 4, 5, 6, 7, 8, "rcurveline"),
            [("C", (1, 2, 4, 6, 9, 12)), ("L", (16, 20))],
        ),
        (
            (7, 8, 1, 2, 3, 4, 5, 6, "rlinecurve"),
            [("L", (7, 8)), ("C", (8, 10, 11, 14, 16, 20))],
        ),
        (
            (1, 2, 3, 4, 5, 6, 7, "hflex"),
            [("C", (1, 0, 3, 3, 7, 3)), ("C", (12, 3, 18, 0, 25, 0))],
        ),
        (
            (1, 1, 1, 1, 1, 1, 1, -1, 1, -1, 1, -1, 50, "flex"),
            [("C", (1, 1, 2, 2, 3, 3)), ("C", (4, 2, 5, 1, 6, 0))],
        ),
        (
            (1, 2, 3, 4, 5, 6, 7, 8, 9, "hflex1"),
            [("C", (1, 2, 4, 6, 9, 6)), ("C", (15, 6, 22, 14, 31, 0))],
        ),
        (
            (10, 1, 10, 1, 10, 0, 10, -1, 10, -1, 7, "flex1"),
            [("C", (10, 1, 20, 2, 30, 2)), ("C", (40, 1, 50, 0, 57, 0))],
        ),
        (
            (1, 10, 1, 10, 0, 10, -1, 10, -1, 10, 7, "flex1"),
            [("C", (1, 10, 2, 20, 2, 30)), ("C", (1, 40, 0, 50, 0, 57))],
        ),
    ],
)
def test_curve_operators(items: tuple, expected: list) -> None:
    segments = _segments(cs(0, 0, "rmoveto", *items, "endchar"))
    assert segments[1:-1] == [(k, tuple(map(float, v))) for k, v in expected]


def test_number_forms() -> None:
    segments = _segments(cs(108, -108, "rmoveto", 1131, -1131, "rlineto", "endchar"))
    assert segments[:2] == [("M", (108.0, -108.0)), ("L", (1239.0, -1239.0))]
    segments = _segments(cs(2000, 1.5, "rmoveto", -20000, 0, "rlineto", "endchar"))
    assert segments[:2] == [("M", (2000.0, 1.5)), ("L", (-18000.0, 1.5))]


def test_width_and_hint_operands_are_skipped() -> None:
    plain = _segments(cs(10, 20, "rmoveto", 5, 5, "rlineto", "endchar"))
    for glyph in (
        cs(99, 10, 20, "rmoveto", 5, 5, "rlineto", "endchar"),
        cs(99, 1, 2, "hstem", 3, 4, "vstem", 10, 20, "rmoveto", 5, 5,
           "rlineto", "endchar"),
        # Nine stems take two mask bytes; the last pair is an implicit vstem.
        cs(*[1] * 16, "hstemhm", 1, 1, "hintmask", b"\xff\x80", "cntrmask",
           b"\x0e\x0b", 10, 20, "rmoveto", 5, 5, "rlineto", "hintmask",
           b"\x0e\x0e", "endchar"),
    ):  # fmt: skip
        assert _segments(glyph) == plain
    assert not _segments(cs(77, "endchar"))


@pytest.mark.parametrize("count", [3, 1300])
def test_local_and_global_subroutines(count: int) -> None:
    bias = 107 if count < 1240 else 1131
    subrs = [cs("return")] * count
    subrs[2] = cs(5, 5, "rlineto", "return")
    gsubrs = [cs("return")] * count
    gsubrs[1] = cs(2 - bias, "callsubr")  # no ``return`` at the end
    glyph = cs(10, 20, "rmoveto", 1 - bias, "callgsubr", "endchar")
    assert _segments(glyph, subrs=subrs, gsubrs=gsubrs)[1] == ("L", (15.0, 25.0))


def test_endchar_inside_a_subroutine() -> None:
    glyph = cs(10, 20, "rmoveto", -107, "callsubr")
    subrs = [cs(5, 5, "rlineto", "endchar")]
    assert len(_segments(glyph, subrs=subrs)) == 3


@pytest.mark.parametrize(
    ("items", "value"),
    [
        ((3, 4, "add"), 7),
        ((9, 4, "sub"), 5),
        ((9, 3, "div"), 3),
        ((3, 4, "mul"), 12),
        ((5, "neg"), -5),
        ((-5, "abs"), 5),
        ((16, "sqrt"), 4),
        ((1, 0, "and"), 0),
        ((1, 0, "or"), 1),
        ((0, "not"), 1),
        ((2, 2, "eq"), 1),
        ((7, 8, "drop"), 7),
        ((7, 3, "put", 3, "get"), 7),
        ((5, 6, 1, 2, "ifelse"), 5),
        ((4, "dup", "add"), 8),
        ((9, 4, "exch", "sub"), -5),
        ((8, 9, 1, "index", "exch", "drop", "exch", "drop"), 8),
        ((1, 2, 3, 3, 1, "roll", "drop", "drop"), 3),
        (("random", 4, "mul"), 2),
    ],
)
def test_arithmetic(items: tuple, value: float) -> None:
    segments = _segments(cs(*items, 0, "rmoveto", 1, 1, "rlineto", "endchar"))
    assert segments[0] == ("M", (float(value), 0.0))


@pytest.mark.parametrize(
    ("glyph", "match"),
    [
        (cs(*[1] * 49, "endchar"), "overflow"),
        (cs(1, "dup", "endchar"), None),
        (cs("endchar")[:0], "without endchar"),
        (cs(1, 1, "rlineto", "endchar"), "before its first moveto"),
        (cs("return"), "outside a subroutine"),
        (cs(0, "callsubr"), "missing subroutine"),
        (cs("add", "endchar"), "underflow"),
        (cs(1, 0, "div", "endchar"), "zero"),
        (cs(-1, "sqrt", "endchar"), "negative"),
        (cs(30000, 30000, "mul", "endchar"), "range"),
        (cs(1, 40, "put", "endchar"), "transient"),
        (b"\x02", "reserved"),
        (b"\x0c\x63", "reserved"),
        (b"\x0c", "truncated"),
        (b"\x1c\x00", "truncated"),
        (cs("hstem", "hintmask"), "without endchar"),
        (cs(1, 1, "hstem", "hintmask"), "hint mask"),
        (cs(1, "flex"), "operands"),
    ],
)
def test_bad_charstrings(glyph: bytes, match: str | None) -> None:
    font = _font(glyph)
    if match is None:
        assert not font.glyph_path(1)
        return
    with pytest.raises(FontError, match=match):
        font.glyph_path(1)


def test_self_calling_and_deeply_nested_subroutines() -> None:
    call = cs(-107, "callsubr")
    with pytest.raises(FontError, match="nest"):
        _font(call, subrs=[call]).glyph_path(1)
    # Ten levels are allowed, the eleventh is not.
    subrs = [cs(i + 1 - 107, "callsubr") for i in range(9)] + [cs("endchar")]
    assert not _font(call, subrs=subrs).glyph_path(1)
    subrs[9:] = [cs(10 - 107, "callsubr"), cs("endchar")]
    with pytest.raises(FontError, match="nest"):
        _font(call, subrs=subrs).glyph_path(1)


def test_operator_budget() -> None:
    # Ten levels of ten calls would run 10**10 operators.
    subrs = [cs(*[i + 1 - 107, "callsubr"] * 10) for i in range(9)] + [cs("return")]
    with pytest.raises(FontError, match="too many operators"):
        _font(cs(-107, "callsubr", "endchar"), subrs=subrs).glyph_path(1)


def test_point_budget() -> None:
    subr = cs(*[1] * 48, "rrcurveto")
    glyph = cs(0, 0, "rmoveto", *[-107, "callsubr"] * 5000, "endchar")
    with pytest.raises(FontError, match="too many points"):
        _font(glyph, subrs=[subr]).glyph_path(1)


def test_font_matrix() -> None:
    glyph = cs(100, 200, "rmoveto", 100, 0, "rlineto", "endchar")
    matrix = ["0.002", "0", "0.001", "0.002", "0", "0"]
    assert _segments(glyph, font_matrix=matrix)[0] == ("M", (400.0, 400.0))
    default = _segments(glyph, units_per_em=2000)
    assert default[0] == ("M", (200.0, 400.0))
    same = ["4.8828125E-4", "0", "0", "4.8828125E-4", "0", "0"]
    assert _segments(glyph, units_per_em=2048, font_matrix=same)[0][1] == (100, 200)


def test_glyphs_are_read_only_when_used() -> None:
    font = _font(cs("endchar"), b"\x02")
    assert not font.glyph_path(1)
    with pytest.raises(FontError):
        font.glyph_path(2)
    with pytest.raises(FontError):
        font.glyph_path(3)


@pytest.mark.parametrize(
    ("version", "table", "match"),
    [(b"OTTO", "CFF2", "CFF2"), (b"OTTO", None, "CFF ")],
)
def test_unsupported_outline_tables(version: bytes, table, match: str) -> None:
    ttf = _make.make_sample_font()
    tables = {}
    for i in range(int.from_bytes(ttf[4:6])):
        rec = ttf[12 + i * 16 : 28 + i * 16]
        offset, length = int.from_bytes(rec[8:12]), int.from_bytes(rec[12:])
        tables[rec[:4].decode()] = ttf[offset : offset + length]
    if table:
        del tables["glyf"], tables["loca"]
        tables[table] = b"\x02\x00\x05\x00\x00"
    with pytest.raises(FontError, match=match):
        parse_truetype(_make.pack_sfnt(tables, sfnt_version=version))


def test_collection_and_raster() -> None:
    otf = _make.make_sample_cff_font()
    ttc = _make.build_ttc([otf, _make.make_sample_font()])
    font = parse_truetype(ttc, index=0)
    assert font.glyph_path(3)
    assert parse_truetype(ttc, index=1).glyph_path(4)
    measurer = TrueTypeMeasurer(font)
    style = {"font-size": 100.0}
    assert measurer.measure_width("AO", style) == pytest.approx(128.0)
    for extra in ({}, {"synthetic_bold": True}, {"synthetic_oblique": 14.0}):
        spec = measurer.font_spec(style)
        if extra:
            from dataclasses import replace

            spec = replace(spec, **extra)
        command = DrawText(Point(10.0, 90.0), "AO x", spec, (0, 0, 0, 255))
        backend = RasterBackend(300, 120, background=(255, 255, 255, 255))
        backend.draw(DisplayList([command]))
        assert 0 in backend.rgba


@pytest.mark.parametrize(
    "fd_select",
    [bytes((0, 0, 0, 1)), _make.build_fd_select3([(0, 0), (2, 1)], 3)],
)
def test_cid_font_uses_each_font_dicts_subroutines(fd_select: bytes) -> None:
    call = cs(0, 0, "rmoveto", -107, "callsubr", "endchar")
    fds = [[cs(10, 0, "rlineto", "return")], [cs(0, 20, "rlineto", "return")]]
    font = _font(call, call, fds=fds, fd_select=fd_select)
    assert list(font.glyph_path(1).segments())[1] == ("L", (10.0, 0.0))
    assert list(font.glyph_path(2).segments())[1] == ("L", (0.0, 20.0))


@pytest.mark.parametrize(
    ("fd_matrix", "top", "expected"),
    [
        (None, None, (10.0, 20.0)),
        (["0.002", "0", "0", "0.002", "0", "0"], None, (20.0, 40.0)),
        (None, ["0.002", "0", "0", "0.002", "0", "0"], (20.0, 40.0)),
        (
            ["0.001", "0", "0", "0.001", "0", "0"],
            ["2", "0", "0", "3", "0", "0"],
            (20.0, 60.0),
        ),
    ],
)
def test_cid_font_matrices(fd_matrix, top, expected) -> None:
    glyph = cs(10, 20, "rmoveto", 1, 1, "rlineto", "endchar")
    segments = _segments(glyph, fds=[[]], fd_matrix=fd_matrix, font_matrix=top)
    assert segments[0] == ("M", expected)


@pytest.mark.parametrize(
    ("fd_select", "match"),
    [
        (bytes((1,)), "format"),
        (_make.build_fd_select3([], 2), "truncated"),
        (_make.build_fd_select3([(0, 0), (1, 0), (1, 0)], 2), "order"),
        (_make.build_fd_select3([(1, 0)], 2), "cover"),
        (_make.build_fd_select3([(0, 0)], 5), "cover"),
    ],
)
def test_bad_fd_select(fd_select: bytes, match: str) -> None:
    with pytest.raises(FontError, match=match):
        _font(cs("endchar"), fds=[[]], fd_select=fd_select)


@pytest.mark.parametrize("fmt", [0, 3])
def test_missing_font_dict(fmt: int) -> None:
    ranges = _make.build_fd_select3([(0, 0), (1, 9)], 2)
    select = bytes((0, 0, 9)) if fmt == 0 else ranges
    font = _font(cs("endchar"), fds=[[]], fd_select=select)
    with pytest.raises(FontError, match="missing font DICT"):
        font.glyph_path(1)


#: StandardEncoding 65 is "A" (SID 34) and 194 is "acute" (SID 125).
_BASE = cs(0, 0, "rmoveto", 100, 0, "rlineto", "endchar")
_ACCENT = cs(400, 10, 10, "rmoveto", 5, 5, "rlineto", "endchar")


@pytest.mark.parametrize("charset_format", [0, 1, 2])
@pytest.mark.parametrize("width", [(), (500,)])
def test_seac(charset_format: int, width: tuple) -> None:
    accented = cs(*width, 30, 700, 65, 194, "endchar")
    segments = _segments(
        accented,
        _BASE,
        _ACCENT,
        charset=[1, 34, 125],
        charset_format=charset_format,
    )
    assert segments == [
        ("M", (0.0, 0.0)),
        ("L", (100.0, 0.0)),
        ("Z", ()),
        ("M", (40.0, 710.0)),
        ("L", (45.0, 715.0)),
        ("Z", ()),
    ]


@pytest.mark.parametrize(
    ("accented", "options", "match"),
    [
        (cs(0, 0, 66, 194, "endchar"), {}, "missing glyph"),
        (cs(0, 0, 9, 194, "endchar"), {}, "missing glyph"),
        (cs(0, 0, 34, 194, "endchar"), {}, "missing glyph"),
        (cs(0, 0, 65, 34, "endchar"), {}, "missing glyph"),
        (cs(0, 0, 65, 65, "endchar"), {"fds": [[]]}, "CID"),
    ],
)
def test_bad_seac(accented: bytes, options: dict, match: str) -> None:
    font = _font(accented, _BASE, _ACCENT, charset=[1, 34, 125], **options)
    with pytest.raises(FontError, match=match):
        font.glyph_path(1)


def test_seac_cannot_nest() -> None:
    accented = cs(0, 0, 65, 194, "endchar")
    font = _font(accented, accented, _ACCENT, charset=[1, 34, 125])
    with pytest.raises(FontError, match="nest"):
        font.glyph_path(1)


def _woff(sfnt: bytes) -> bytes:
    """An uncompressed WOFF 1 container."""
    count = int.from_bytes(sfnt[4:6])
    directory, payload = b"", b""
    for i in range(count):
        tag, checksum, offset, length = struct.unpack_from(">4sIII", sfnt, 12 + i * 16)
        at = 44 + count * 20 + len(payload)
        directory += struct.pack(">4sIIII", tag, at, length, length, checksum)
        payload += sfnt[offset : offset + length] + bytes(-length % 4)
    total = 44 + len(directory) + len(payload)
    header = struct.pack(
        ">4s4sIHHIHHIIIII", b"wOFF", sfnt[:4], total, count, 0, len(sfnt), 1, 0,
        0, 0, 0, 0, 0,
    )  # fmt: skip
    return header + directory + payload


def test_woff_source_and_web_font(tmp_path: FilePath) -> None:
    otf = _make.make_sample_cff_font()
    woff = _woff(otf)
    assert parse_truetype(woff).glyph_path(2) == parse_truetype(otf).glyph_path(2)
    (tmp_path / "a.otf").write_bytes(otf)
    (tmp_path / "b.woff").write_bytes(woff)
    (tmp_path / "c.ttc").write_bytes(_make.build_ttc([otf, _make.make_sample_font()]))
    source = SystemFontSource([tmp_path])
    faces = source.faces()
    assert len(faces) == 4
    assert not source.errors
    for face in faces:
        assert face.has_character(ord("A"))
        assert face.open().glyph_path(face.open().glyph_id(ord("A")))
    html = (
        "<style>@font-face{font-family:w;src:url(f.otf) format('opentype')}</style>"
        "<p style='font:100px w'>AO</p>"
    )
    page = Page(
        dom.parse(html),
        fonts=source,
        loader=lambda url: otf,
        url="http://test/",
    )
    backend = RasterBackend(300, 200, background=(255, 255, 255, 255))
    page.paint(backend)
    assert 0 in backend.rgba
    assert not page.font_errors


class _Source:
    def __init__(self, data: bytes) -> None:
        self._font = parse_truetype(data)

    def faces(self):
        font = self._font

        class Face:
            family, weight, width, style = "TestCFF", 400, 5, "normal"

            def open(self):
                return font

            def has_character(self, code_point):
                return bool(font.glyph_id(code_point))

        return (Face(),)


def test_broken_web_font_is_reported() -> None:
    otf = _make.build_otf(
        _make.build_cff([b"\x02", cs("endchar")]), [500, 500], {ord("A"): 1}
    )
    html = (
        "<style>@font-face{font-family:w;src:url(f.otf)}</style>"
        "<p style='font:20px w, TestCFF'>A</p>"
    )
    fallback = _make.make_sample_cff_font()
    page = Page(
        dom.parse(html),
        fonts=_Source(fallback),
        loader=lambda url: otf,
        url="http://test/",
    )
    page.paint(RasterBackend(100, 100))
    assert page.font_errors


def test_cff2_is_recorded_by_the_source(tmp_path: FilePath) -> None:
    tables = {"CFF2": b"\x02\x00\x05\x00\x00", "name": b"", "OS/2": b""}
    (tmp_path / "var.otf").write_bytes(_make.pack_sfnt(tables, b"OTTO"))
    source = SystemFontSource([tmp_path])
    assert not source.faces()
    assert "CFF2" in source.errors[0][1]


@pytest.mark.parametrize("error", [ProgressCancelled, ValueError])
def test_cancel_at_every_parse_report(
    monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    monkeypatch.setattr(progress, "_INTERVAL", 0)
    monkeypatch.setattr(progress, "_STRIDE_LIMIT", 1)
    ranges = _make.build_fd_select3([(i, 0) for i in range(600)], 600)
    data = _make.build_otf(
        _make.build_cff([cs("endchar")] * 600, fds=[[]], fd_select=ranges),
        [500] * 600,
    )
    count = 0

    def note(event: object) -> None:
        nonlocal count
        count += 1

    parse_truetype(data, progress=note)
    assert count > 2
    for stop in range(count):
        left = stop

        def fail(event: object) -> None:
            nonlocal left
            if not left:
                raise error("stop")
            left -= 1

        with pytest.raises(error):
            parse_truetype(data, progress=fail)
    assert parse_truetype(data).num_glyphs == 600
