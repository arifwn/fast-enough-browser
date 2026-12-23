"""CSS face selection, coverage fallback and synthesis."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from fastenough.css.values import (
    FontDescriptorRange,
    FontStyleRange,
    GenericFamily,
    Percentage,
)
from fastenough.renderer import FontError, FontMatcher


@dataclass
class Face:
    family: str = "Example"
    weight: object = 400
    width: object = 5
    style: object = "normal"
    covered: frozenset[int] = frozenset({65})
    broken: bool = False

    def has_character(self, code_point):
        return code_point in self.covered

    def open(self):
        if self.broken:
            raise FontError("broken")
        return self


@dataclass
class Source:
    items: list[Face]

    def faces(self):
        return tuple(self.items)


def pick(faces, **props):
    style = {"font-family": ("Example",), **props}
    return FontMatcher([Source(faces)], generic={}).match(style, 65).face


@pytest.mark.parametrize(
    ("desired", "values", "expected"),
    [
        (75, [3, 4], 3),
        (80, [3, 4], 3),
        (100, [4, 6], 4),
        (101, [4, 6], 6),
        (130, [6, 8], 8),
        (90, [6, 7], 6),
    ],
)
def test_width_order(desired, values, expected):
    faces = [Face(width=v) for v in values]
    assert pick(faces, **{"font-width": Percentage(desired)}).width == expected


@pytest.mark.parametrize(
    ("desired", "values", "expected"),
    [
        (400, [300, 500, 600], 500),
        (450, [400, 500, 600], 500),
        (500, [400, 600], 400),
        (350, [300, 400], 300),
        (600, [500, 700], 700),
        (350, [400, 500], 400),
        (600, [400, 500], 500),
        (400, [300, 600], 300),
    ],
)
def test_weight_order(desired, values, expected):
    faces = [Face(weight=v) for v in values]
    assert pick(faces, **{"font-weight": desired}).weight == expected


def test_descriptor_ranges_and_priority():
    ranged = Face(
        width=FontDescriptorRange(Percentage(75), Percentage(100)), weight=(300, 500)
    )
    other = Face(width=5, weight=800)
    assert (
        pick([other, ranged], **{"font-width": Percentage(90), "font-weight": 400})
        is ranged
    )
    # Width wins even over a closer weight.
    narrow = Face(width=3, weight=100)
    assert (
        pick([other, narrow], **{"font-width": Percentage(75), "font-weight": 800})
        is narrow
    )


@pytest.mark.parametrize(
    ("requested_style", "angles", "expected"),
    [
        (("oblique", 20), [10, 30], 30),
        (("oblique", 8), [4, 10], 4),
        (("oblique", -20), [-10, -30], -30),
        (("oblique", -8), [-4, -10], -4),
    ],
)
def test_oblique_angles(requested_style, angles, expected):
    faces = [Face(style=FontStyleRange(a, a)) for a in angles]
    assert pick(faces, **{"font-style": requested_style}).style.start == expected


def test_styles_and_synthesis():
    normal, italic, oblique = Face(), Face(style="italic"), Face(style="oblique")
    assert pick([normal, italic, oblique], **{"font-style": "normal"}) is normal
    assert pick([normal, italic, oblique], **{"font-style": "italic"}) is italic
    assert pick([normal, italic, oblique], **{"font-style": "oblique"}) is oblique
    match = FontMatcher([Source([normal])]).match(
        {"font-family": ("Example",), "font-style": "italic", "font-weight": 700}, 65
    )
    assert match.synthetic_oblique
    assert match.oblique_angle == 14
    assert match.synthetic_bold
    match = FontMatcher([Source([normal])]).match(
        {
            "font-family": ("Example",),
            "font-style": "italic",
            "font-weight": 700,
            "font-synthesis-style": "none",
            "font-synthesis-weight": "none",
        },
        65,
    )
    assert not match.synthetic_oblique
    assert not match.synthetic_bold


def test_fallback_and_marks():
    first = Face("First", covered=frozenset({65, 0x301}))
    second = Face("Second", covered=frozenset({66, 0x301}))
    third = Face("Last", covered=frozenset({67}))
    matcher = FontMatcher(
        [Source([first, second, third])], generic={"serif": ("Second",)}
    )
    style = {"font-family": ("First",)}
    a = matcher.match(style, 65)
    assert a.face is first
    assert matcher.match(style, 66).face is second
    assert matcher.match(style, 67).face is third
    assert matcher.match(style, 0x301, base=a).face is first
    assert matcher.match(style, 0x302, base=a).face is first
    assert matcher.match(style, 0x10FFFF).face is first
    assert matcher.match({"font-family": (GenericFamily("serif"),)}, 66).face is second


def test_failure_skips_face_and_records():
    broken, good = Face(broken=True), Face()
    matcher = FontMatcher([Source([broken, good])])
    assert matcher.match({"font-family": ("Example",)}, 65).face is good
    assert len(matcher.errors) == 1
    assert matcher.errors[0][1] == "broken"
    assert matcher.match({"font-family": ("Example",)}, 65).face is good
    assert len(matcher.errors) == 1


@pytest.mark.slow
def test_cache_bounded_and_long_family_list():
    matcher = FontMatcher([Source([Face()])], generic={})
    style = {"font-family": tuple(f"missing{i}" for i in range(50))}
    for cp in range(100_000):
        matcher.match(style, cp)
    assert len(matcher._cache) == 4096


def test_notdef_prefers_requested_family():
    other, wanted = Face("Other"), Face("Wanted")
    matcher = FontMatcher([Source([other, wanted])], generic={})
    assert matcher.match({"font-family": ("Wanted",)}, 0x10FFFF).face is wanted


def test_shallow_oblique_prefers_italic_to_normal():
    normal, italic = Face(), Face(style="italic")
    assert pick([normal, italic], **{"font-style": ("oblique", 5)}) is italic


def test_matching_real_computed_style(tmp_path):
    import importlib.util
    from pathlib import Path

    from fastenough import dom
    from fastenough.css import StyleResolver
    from fastenough.renderer import SystemFontSource

    spec = importlib.util.spec_from_file_location(
        "_matching_make", Path(__file__).parent / "data" / "ttf" / "make.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "sample.ttf").write_bytes(module.make_sample_font())
    source = SystemFontSource([tmp_path])
    face = source.faces()[0]
    doc = dom.parse(f'<p style="font-family: {face.family}; font-weight:700">A</p>')
    element = doc.query_selector("p")
    style = StyleResolver().computed_style(element)
    result = FontMatcher([source]).match(style, ord("A"))
    assert result.face is face
    assert result.synthetic_bold


def test_oblique_only_synthesis():
    matcher = FontMatcher([Source([Face()])])
    style = {
        "font-family": ("Example",),
        "font-synthesis-style": "oblique-only",
        "font-style": "italic",
    }
    assert not matcher.match(style, 65).synthetic_oblique
    style["font-style"] = "oblique"
    assert matcher.match(style, 65).synthetic_oblique


def test_missing_glyph_skips_the_family_not_an_unmatched_style():
    preferred = Face("First", weight=400, covered=frozenset())
    wrong_weight = Face("First", weight=700, covered=frozenset({65}))
    fallback = Face("Second")
    matcher = FontMatcher([Source([preferred, wrong_weight, fallback])], generic={})
    assert matcher.match({"font-family": ("First", "Second")}, 65).face is fallback


def test_last_resort_orders_families_and_matches_face_descriptors():
    bold = Face("Zulu", weight=700)
    normal = Face("Zulu")
    alpha = Face("Alpha")
    matcher = FontMatcher([Source([bold, normal, alpha])], generic={})
    assert matcher.match({"font-family": ("Missing",)}, 65).face is alpha
    matcher = FontMatcher(
        [Source([bold, normal, alpha])], generic={}, fallback=("Zulu",)
    )
    assert matcher.match({"font-family": ("Missing",)}, 65).face is normal
    assert (
        matcher.match({"font-family": ("Missing",), "font-weight": 700}, 65).face
        is bold
    )
