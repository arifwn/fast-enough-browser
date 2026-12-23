"""Measuring text with requested and fallback font faces."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from fastenough.renderer import (
    FontMatcher,
    MatchingMeasurer,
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
