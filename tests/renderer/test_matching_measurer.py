"""Measuring text with requested and fallback font faces."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fastenough import dom
from fastenough.renderer import (
    DisplayList,
    DrawText,
    DrawTextClip,
    FontMatcher,
    FontSpec,
    MatchingMeasurer,
    Page,
    Point,
    RasterBackend,
    TrueTypeFont,
    TrueTypeMeasurer,
)


def test_matching_runs_and_first_face_metrics():
    spec = importlib.util.spec_from_file_location(
        "_matched_make", Path(__file__).parent / "data" / "ttf" / "make.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    font = TrueTypeFont.from_bytes(module.make_sample_font())
    other_font = TrueTypeFont.from_bytes(module.make_sample_font())
    other_font._ascender *= 2
    other_font._key += ":fallback"

    class Face:
        weight = 400
        width = 5
        style = "normal"

        def __init__(self, family, covered, face_font):
            self.family = family
            self.covered = covered
            self.font = face_font

        def has_character(self, cp):
            return cp in self.covered

        def open(self):
            return self.font

    first = Face("First", {ord("A"), 0x301}, font)
    second = Face("Second", {ord("B"), 0x301}, other_font)

    class Source:
        def faces(self):
            return (first, second)

    measurer = MatchingMeasurer(FontMatcher([Source()], generic={}, fallback=()))
    style = {"font-family": ("First", "Second"), "font-size": 20.0}
    runs = list(measurer.runs("AB\u0301A", style))
    assert [(text, match.face) for text, match in runs] == [
        ("A", first),
        ("B\u0301", second),
        ("A", first),
    ]
    single = TrueTypeMeasurer(font)
    assert measurer.measure_width("AB\u0301A", style) == sum(
        single.measure_width(text, style) for text, _ in runs
    )
    assert measurer.font_metrics(style) == single.font_metrics(style)
    assert measurer.line_height(style) == single.line_height(style)
    assert measurer.font_metrics(style) != TrueTypeMeasurer(other_font).font_metrics(
        style
    )

    page = Page(
        dom.parse('<p style="font: 20px First, Second">ABA</p>'),
        viewport_width=200,
        measurer=measurer,
    )
    backend = RasterBackend(200, 80, fonts=measurer)
    commands = [cmd for cmd in page.display_list() if isinstance(cmd, DrawText)]
    assert [(cmd.text, cmd.font.key) for cmd in commands] == [
        ("A", font.key),
        ("B", other_font.key),
        ("A", font.key),
    ]
    assert commands[1].origin.x > commands[0].origin.x
    assert commands[2].origin.x > commands[1].origin.x
    page.paint(backend)
    assert any(backend.rgba)

    def draw(bold=False, oblique=0.0):
        backend = RasterBackend(100, 100)
        spec = FontSpec(60, 400, "normal", font.key, oblique, bold)
        backend.draw(DisplayList([DrawText(Point(10, 75), "A", spec, (0, 0, 0, 255))]))
        return backend.rgba

    plain = draw()
    assert draw(bold=True) != plain
    assert draw(oblique=14) != plain

    effects = Page(
        dom.parse(
            '<p style="font: 20px First, Second;text-shadow:1px 1px red;'
            "text-decoration:underline;background:linear-gradient(red,blue);"
            'background-clip:text;color:transparent">ABA</p>'
        ),
        viewport_width=200,
        measurer=measurer,
    )
    clips = [cmd for cmd in effects.display_list() if isinstance(cmd, DrawTextClip)]
    assert clips
    keys = {
        cmd.font.key for clip in clips for cmd in clip.mask if isinstance(cmd, DrawText)
    }
    assert keys == {font.key, other_font.key}

    doc = dom.parse('<p style="font: 20px First, Second">ABA</p>')
    source_page = Page(doc, viewport_width=200, fonts=Source())
    matcher_page = Page(doc, viewport_width=200, fonts=measurer.matcher)
    assert isinstance(source_page.measurer, MatchingMeasurer)
    assert isinstance(matcher_page.measurer, MatchingMeasurer)
    target = RasterBackend(200, 80)
    source_page.paint(target)
    assert target._explicit_fonts is None
    with pytest.raises(ValueError, match="fonts and measurer"):
        Page(doc, measurer=measurer, fonts=Source())
