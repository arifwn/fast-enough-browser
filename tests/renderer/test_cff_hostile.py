"""Broken and hostile CFF fonts (step 6h-4).

Every case either works or ends in ``FontError``, and through ``@font-face``
in ``Page.font_errors``.
"""

from __future__ import annotations

import importlib.util
import random
import struct
import time
from pathlib import Path as FilePath

import pytest

from fastenough import dom
from fastenough.renderer import FontError, Page, RasterBackend, parse_truetype

_spec = importlib.util.spec_from_file_location(
    "_cff_hostile_make", FilePath(__file__).parent / "data" / "ttf" / "make.py"
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)
cs = _make.charstring


def _exercise(data: bytes) -> None:
    """Parse and read every glyph; only ``FontError`` may come out."""
    try:
        font = parse_truetype(data)
    except FontError:
        return
    for glyph in range(min(font.num_glyphs, 16)):
        try:
            font.advance_width(glyph)
            font.glyph_bounds(glyph)
        except FontError:
            pass


def _fonts() -> list[bytes]:
    """A name-keyed font with subroutines and ``seac``, and a CID-keyed one."""
    call = cs(0, 0, "rmoveto", -107, "callsubr", -107, "callgsubr", "endchar")
    glyphs = [cs("endchar"), call, cs(0, 0, 65, 194, "endchar"), call]
    named = _make.build_cff(
        glyphs,
        subrs=[cs(10, 0, "rlineto", "return")],
        gsubrs=[cs(0, 9, "rlineto", "return")],
        charset=[34, 1, 125],
    )
    keyed = _make.build_cff(
        [cs("endchar"), call, call],
        gsubrs=[cs(0, 9, "rlineto", "return")],
        fds=[[cs(10, 0, "rlineto", "return")], [cs(0, 8, "rlineto", "return")]],
        fd_select=_make.build_fd_select3([(0, 0), (2, 1)], 3),
        fd_matrix=["0.001", "0", "0", "0.001", "0", "0"],
    )
    cmap = {ord("A"): 1, ord("B"): 2}
    return [
        _make.build_otf(named, [500] * 4, cmap),
        _make.build_otf(keyed, [500] * 3, cmap),
    ]


def test_the_fonts_are_valid() -> None:
    for data in _fonts():
        font = parse_truetype(data)
        assert font.glyph_path(1)
        assert font.glyph_path(2)


@pytest.mark.slow
def test_truncation_at_every_byte() -> None:
    for data in _fonts():
        for end in range(len(data)):
            _exercise(data[:end])
        # Truncate the CFF table alone, leaving the sfnt around it whole.
        count = int.from_bytes(data[4:6])
        for i in range(count):
            at = 12 + i * 16
            if data[at : at + 4] == b"CFF ":
                length = int.from_bytes(data[at + 12 : at + 16])
                for end in range(length):
                    cut = bytearray(data)
                    cut[at + 12 : at + 16] = end.to_bytes(4)
                    _exercise(bytes(cut))
                break
        else:
            raise AssertionError("no CFF table")


@pytest.mark.slow
def test_seeded_byte_flips() -> None:
    rng = random.Random(6400)
    fonts = _fonts()
    for i in range(10_000):
        data = bytearray(fonts[i % 2])
        cff = data.index(b"\x01\x00\x04\x04")
        # Half of the runs stay inside the CFF table.
        start = cff if i % 4 < 2 else 0
        for _ in range(rng.randrange(1, 5)):
            data[rng.randrange(start, len(data))] = rng.randrange(256)
        _exercise(bytes(data))


def _raw_cff(charstrings_index: bytes, count: int = 2) -> bytes:
    """A font whose CharStrings INDEX is replaced by raw bytes."""
    cff = _make.build_cff([cs("endchar")] * count)
    good = _make.build_index([cs("endchar")] * count)
    assert cff.endswith(good)
    return _make.build_otf(cff[: -len(good)] + charstrings_index, [500] * count)


def _index(off_size: int, offsets: list[int], data: bytes = b"\x0e\x0e") -> bytes:
    width = max(off_size, 1)
    return (
        struct.pack(">HB", len(offsets) - 1, off_size)
        + b"".join(o.to_bytes(width, "big") for o in offsets)
        + data
    )


def _charstring_font(glyph: bytes, **options) -> bytes:
    return _make.build_otf(
        _make.build_cff([cs("endchar"), glyph], **options),
        [500, 500],
        {ord("A"): 1},
    )


_CALL = cs(-107, "callsubr")
_HOSTILE = {
    "self-call": _charstring_font(_CALL, subrs=[_CALL]),
    "global-self-call": _charstring_font(
        cs(-107, "callgsubr"), gsubrs=[cs(-107, "callgsubr")]
    ),
    "nesting": _charstring_font(
        _CALL, subrs=[cs(i - 106, "callsubr") for i in range(12)]
    ),
    "stack": _charstring_font(cs(*[1] * 100, "endchar")),
    "stack-dup": _charstring_font(cs(1, *["dup"] * 60, "endchar")),
    "billion-laughs": _charstring_font(
        cs(-107, "callsubr", "endchar"),
        subrs=[cs(*[i - 106, "callsubr"] * 10) for i in range(9)] + [cs("return")],
    ),
    "offsets-backwards": _raw_cff(_index(1, [1, 3, 2], b"\x0e\x0e")),
    "offsets-past-end": _raw_cff(_index(1, [1, 200, 3])),
    "last-offset-past-end": _raw_cff(_index(4, [1, 2, 1 << 30])),
    "first-offset": _raw_cff(_index(1, [0, 2, 3])),
    "off-size-0": _raw_cff(_index(0, [1, 2, 3])),
    "off-size-5": _raw_cff(_index(5, [1, 2, 3])),
    "missing-font-dict": _make.build_otf(
        _make.build_cff(
            [cs("endchar")] * 2,
            fds=[[]],
            fd_select=_make.build_fd_select3([(0, 0), (1, 7)], 2),
        ),
        [500, 500],
        {ord("A"): 1},
    ),
    "huge-matrix": _charstring_font(
        cs(9, 9, "rmoveto", 9, 9, "rlineto", "endchar"),
        font_matrix=["1000", "0", "0", "1000", "0", "0"],
    ),
}


@pytest.mark.parametrize("name", _HOSTILE)
def test_hostile_font_fails_with_font_error(name: str) -> None:
    with pytest.raises(FontError):
        parse_truetype(_HOSTILE[name]).glyph_path(1)


@pytest.mark.parametrize("name", _HOSTILE)
def test_hostile_web_font_is_reported(name: str) -> None:
    html = (
        "<style>@font-face{font-family:w;src:url(f.otf)}</style>"
        "<p style='font:20px w'>A</p>"
    )
    page = Page(
        dom.parse(html),
        fonts=_Source(_make.make_sample_cff_font()),
        loader=lambda url: _HOSTILE[name],
        url="http://test/",
    )
    page.paint(RasterBackend(100, 100))
    assert page.font_errors


def test_broken_mark_in_a_web_font_is_reported() -> None:
    font = _make.build_otf(
        _make.build_cff([cs("endchar"), cs("endchar"), b"\x02"]),
        [500] * 3,
        {ord("e"): 1, 0x301: 2},
    )
    html = (
        "<style>@font-face{font-family:w;src:url(f.otf)}</style>"
        "<p style='font:20px w'>e\u0301</p>"
    )
    page = Page(
        dom.parse(html),
        fonts=_Source(_make.make_sample_cff_font()),
        loader=lambda url: font,
        url="http://test/",
    )
    page.paint(RasterBackend(100, 100))
    assert page.font_errors


class _Source:
    """One fallback face, so that no test reads the system fonts."""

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


def test_largest_cid_font_with_ranges_out_of_order() -> None:
    ranges = [(i, 0) for i in range(65535)]
    ranges[40000], ranges[40001] = ranges[40001], ranges[40000]
    cff = _make.build_cff(
        [b"\x0e"] * 65535,
        fds=[[]],
        fd_select=_make.build_fd_select3(ranges, 65535),
    )
    data = _make.build_otf(cff, [500] * 65535)
    start = time.perf_counter()
    with pytest.raises(FontError, match="order"):
        parse_truetype(data)
    ranges.sort()
    good = _make.build_cff(
        [b"\x0e"] * 65535,
        fds=[[]],
        fd_select=_make.build_fd_select3(ranges, 65535),
    )
    font = parse_truetype(_make.build_otf(good, [500] * 65535))
    assert not font.glyph_path(65534)
    assert time.perf_counter() - start < 30


@pytest.mark.slow
def test_outline_cache_is_bounded_by_size() -> None:
    subr = cs(*[1] * 48, "rrcurveto")
    glyph = cs(0, 0, "rmoveto", *[-107, "callsubr"] * 4000, "endchar")
    font = parse_truetype(
        _make.build_otf(
            _make.build_cff([cs("endchar")] + [glyph] * 15, subrs=[subr]),
            [500] * 16,
        )
    )
    # About 190,000 numbers each; only ten fit the budget.
    paths = [font.glyph_path(i) for i in range(1, 16)]
    assert all(len(path.coords) > 190_000 for path in paths)
    assert font._cached_coords <= 2_000_000
    assert len(font._path_cache) == 10
