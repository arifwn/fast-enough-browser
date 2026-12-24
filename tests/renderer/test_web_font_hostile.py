"""Bounded malformed-font checks through the web-font source."""

from __future__ import annotations

import importlib.util
import random
import struct
from pathlib import Path

import pytest

from fastenough import css
from fastenough.renderer import FontError
from fastenough.renderer.fonts.web import WebFontSource

_spec = importlib.util.spec_from_file_location(
    "_web_hostile_make", Path(__file__).parent / "data" / "ttf" / "make.py"
)
assert _spec
assert _spec.loader
_make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_make)


def _try_font(data):
    sheet = css.parse_stylesheet("@font-face{font-family:F;src:url(font)}")
    source = WebFontSource(css.StyleResolver(author=sheet), lambda _: data)
    try:
        source.faces()[0].has_character(65)
    except FontError:
        assert source.errors


@pytest.mark.slow
def test_truncation_and_seeded_bit_flips(monkeypatch):
    from fastenough.renderer.fonts import web

    monkeypatch.setattr(web._LOG, "disabled", True)
    font = _make.make_sample_font()
    for end in range(len(font)):
        _try_font(font[:end])
    randomizer = random.Random(0x6A3)
    for _ in range(10_000):
        data = bytearray(font)
        data[randomizer.randrange(len(data))] ^= 1 << randomizer.randrange(8)
        _try_font(bytes(data))


def test_loca_outside_glyf_is_reported(monkeypatch):
    from fastenough.renderer.fonts import web

    monkeypatch.setattr(web._LOG, "disabled", True)
    data = bytearray(_make.make_sample_font())
    count = struct.unpack_from(">H", data, 4)[0]
    for i in range(count):
        tag, _, offset, size = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if tag == b"loca":
            data[offset + size - 2 : offset + size] = b"\xff\xff"
            break
    else:
        raise AssertionError("no loca table")
    _try_font(bytes(data))


@pytest.mark.slow
def test_large_composite_chain_and_cmap(monkeypatch):
    from fastenough.renderer.fonts import web

    monkeypatch.setattr(web._LOG, "disabled", True)
    glyphs = [_make.EmptyGlyph(500)]
    glyphs.extend(
        _make.CompositeGlyph([_make.CompositeComponent(min(i + 1, 65534))], 500)
        for i in range(1, 65535)
    )
    _try_font(_make.build_ttf(glyphs, {65: 1}, loca_format=1))
    subtable = _make.build_cmap_format12([(i, i, 1) for i in range(65535)])
    cmap = _make.build_cmap_table([(3, 10, subtable)])
    _try_font(
        _make.build_ttf([_make.EmptyGlyph(500), _make.EmptyGlyph(500)], cmap_table=cmap)
    )


@pytest.mark.slow
@pytest.mark.parametrize("shape", ["ranges", "families", "sources"])
def test_hostile_font_rules_scale(shape, monkeypatch):
    import time

    from fastenough.renderer import FontMatcher
    from fastenough.renderer.fonts import web

    monkeypatch.setattr(web._LOG, "disabled", True)

    class Face:
        family = "Fallback"
        weight = 400
        width = 5
        style = "normal"

        def has_character(self, cp):
            return True

        def open(self):
            return self

    class Source:
        def faces(self):
            return (Face(),)

    def measure(n):
        if shape == "ranges":
            rules = "".join(
                f"@font-face{{font-family:F;src:url(f{i});unicode-range:U+{i:04X}}}"
                for i in range(n)
            )
            families = ("F", "Fallback")
        elif shape == "families":
            rules = "".join(
                f"@font-face{{font-family:F{i};src:url(f{i})}}" for i in range(n)
            )
            families = (*[f"F{i}" for i in range(n)], "Fallback")
        else:
            entries = ",".join(f"url(f{i})" for i in range(n))
            rules = f"@font-face{{font-family:F;src:{entries}}}"
            families = ("F", "Fallback")
        start = time.perf_counter()
        sheet = css.parse_stylesheet(rules)
        source = WebFontSource(css.StyleResolver(author=sheet), lambda _: b"bad")
        matcher = FontMatcher([source, Source()], generic={}, fallback=())
        matcher.match({"font-family": families}, 0)
        return time.perf_counter() - start

    small_n = 5000 if shape == "ranges" else 500
    small = measure(small_n)
    large = measure(small_n * 2)
    print(f"{shape}: {small:.3f}s / {large:.3f}s ({large / max(small, 1e-9):.2f}x)")
    assert large < max(small * 5, 0.1), f"{shape}: {small:.3f}s vs {large:.3f}s"
