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
    TextBackend,
    TrueTypeFont,
    TrueTypeMeasurer,
)


def test_matching_runs_and_first_face_metrics(monkeypatch):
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

    def line_height(text, line_height="normal"):
        document = dom.parse(
            f'<div style="font:20px/{line_height} First, Second">{text}</div>'
        )
        root = Page(document, measurer=measurer).layout()
        pending = [root]
        while pending:
            box = pending.pop()
            if getattr(box, "lines", None):
                return box.lines[0].rect.height
            pending.extend(box.children)
        raise AssertionError("missing line")

    assert line_height("AB") > line_height("A")
    assert line_height("AB", "1") == pytest.approx(line_height("A", "1"))

    count = 0
    original_measure = TrueTypeMeasurer.measure_width

    def counted(self, text, run_style):
        nonlocal count
        count += 1
        return original_measure(self, text, run_style)

    monkeypatch.setattr(TrueTypeMeasurer, "measure_width", counted)
    long_text = "A" * 200
    assert measurer.measure_width(long_text, style) == measurer.measure_width(
        long_text, style
    )
    assert count == 1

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

    mono_doc = dom.parse('<p style="font-family:monospace">A</p>')
    element = mono_doc.query_selector("p")
    assert (
        Page(mono_doc).resolver_for_width(200).computed_style(element)["font-size"]
        == 16
    )
    assert (
        Page(mono_doc, fonts=Source())
        .resolver_for_width(200)
        .computed_style(element)["font-size"]
        == 13
    )

    text_doc = dom.parse(
        '<div style="font-family:monospace;width:10em">'
        "one two three four five six seven eight nine ten eleven</div>"
    )
    text_backend = TextBackend(columns=40)
    expected_text = text_backend.render(Page(text_doc)).to_string()
    matched_page = Page(text_doc, fonts=Source())
    assert text_backend.render(matched_page).to_string() == expected_text
    element = text_doc.query_selector("div")
    assert (
        matched_page.resolver_for_width(320).computed_style(element)["font-size"] == 13
    )
    assert text_backend.render(matched_page).to_string() == expected_text


@pytest.mark.slow
def test_alternating_scripts_and_long_family_list(tmp_path):
    from fastenough.renderer import SystemFontSource

    spec = importlib.util.spec_from_file_location(
        "_hostile_make", Path(__file__).parent / "data" / "ttf" / "make.py"
    )
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (tmp_path / "font.ttf").write_bytes(module.make_sample_font())
    source = SystemFontSource([tmp_path])
    face = source.faces()[0]
    style = {"font-family": (*[f"missing{i}" for i in range(49)], face.family)}
    measurer = MatchingMeasurer(FontMatcher([source], generic={}, fallback=()))
    half = measurer.measure_width("AЖ" * 25_000, style)
    full = measurer.measure_width("AЖ" * 50_000, style)
    assert full == pytest.approx(half * 2)
    assert len(measurer.matcher._cache) <= 4096


def test_synthetic_bold_expands_on_each_side_and_respects_clip():
    from fastenough.renderer.backends._text_tt import _embolden
    from fastenough.renderer.vector import Mask

    point = Mask.from_bytes(1, 1, 1, 1, bytes([255]))
    expanded = _embolden(point, 1.0, (0, 0, 3, 3))
    assert expanded is not None
    assert (expanded.x, expanded.y, expanded.width, expanded.height) == (0, 0, 3, 3)
    assert expanded.to_bytes() == bytes([255]) * 9
    clipped = _embolden(point, 1.0, (1, 1, 3, 3))
    assert clipped is not None
    assert (clipped.x, clipped.y, clipped.width, clipped.height) == (1, 1, 2, 2)
    assert clipped.to_bytes() == bytes([255]) * 4
