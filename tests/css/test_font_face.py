"""Tests for ``@font-face`` parsing, ``StyleResolver.font_faces``, and serialization."""

from __future__ import annotations

import pytest

from fastenough import css
from fastenough.css import Origin, StyleResolver, parser, properties, serialize, values


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("font-family", "Inter", ("font-family", "Inter")),
        ("font-family", '"Open Sans"', ("font-family", "Open Sans")),
        ("font-family", "Segoe UI Emoji", ("font-family", "Segoe UI Emoji")),
        ("font-family", '"serif"', ("font-family", "serif")),
        (
            "src",
            'url("a.woff2") format(woff2)',
            ("src", (values.FontSrcUrl(values.URL("a.woff2"), "woff2", ()),)),
        ),
        (
            "src",
            'url("a.woff2") format("woff2-variations")',
            (
                "src",
                (values.FontSrcUrl(values.URL("a.woff2"), "woff2", ("variations",)),),
            ),
        ),
        (
            "src",
            'url(bad.eot) format("bogus"), local("My Font"), url(ok.ttf) tech(variations, color-colrv1)',
            (
                "src",
                (
                    values.FontSrcLocal("My Font"),
                    values.FontSrcUrl(
                        values.URL("ok.ttf"), None, ("variations", "color-colrv1")
                    ),
                ),
            ),
        ),
        ("font-style", "auto", ("font-style", "auto")),
        ("font-style", "italic", ("font-style", "italic")),
        ("font-style", "oblique", ("font-style", "oblique")),
        (
            "font-style",
            "oblique 14deg",
            ("font-style", values.FontStyleRange(14.0, 14.0)),
        ),
        (
            "font-style",
            "oblique 20deg 10deg",
            ("font-style", values.FontStyleRange(10.0, 20.0)),
        ),
        (
            "font-style",
            "oblique -10deg 15deg",
            ("font-style", values.FontStyleRange(-10.0, 15.0)),
        ),
        ("font-weight", "auto", ("font-weight", "auto")),
        ("font-weight", "normal", ("font-weight", 400.0)),
        ("font-weight", "bold", ("font-weight", 700.0)),
        (
            "font-weight",
            "700 100",
            ("font-weight", values.FontDescriptorRange(100.0, 700.0)),
        ),
        ("font-width", "auto", ("font-width", "auto")),
        ("font-width", "condensed", ("font-width", values.Percentage(75.0))),
        ("font-stretch", "expanded", ("font-width", values.Percentage(125.0))),
        (
            "font-width",
            "150% 50%",
            (
                "font-width",
                values.FontDescriptorRange(
                    values.Percentage(50.0), values.Percentage(150.0)
                ),
            ),
        ),
        (
            "unicode-range",
            "U+0025-00FF, U+4??, U+???",
            ("unicode-range", ((0x25, 0xFF), (0x400, 0x4FF), (0x0, 0xFFF))),
        ),
        ("font-display", "swap", ("font-display", "swap")),
        (
            "font-feature-settings",
            '"liga" on',
            ("font-feature-settings", (("liga", 1),)),
        ),
        (
            "font-variation-settings",
            '"wght" 550',
            ("font-variation-settings", (("wght", 550.0),)),
        ),
        ("font-language-override", '"SRB"', ("font-language-override", ("SRB",))),
        ("ascent-override", "normal", ("ascent-override", "normal")),
        ("ascent-override", "95%", ("ascent-override", values.Percentage(95.0))),
        ("descent-override", "25%", ("descent-override", values.Percentage(25.0))),
        ("line-gap-override", "0%", ("line-gap-override", values.Percentage(0.0))),
        ("size-adjust", "110%", ("size-adjust", values.Percentage(110.0))),
    ],
)
def test_font_face_descriptor_valid(name, value, expected):
    assert properties.parse_font_face_descriptor(name, value) == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("font-family", "serif"),
        ("font-family", "inherit"),
        ("font-family", "A, B"),
        ("font-family", "menu"),
        ("src", 'url(a.woff2) format("unknown")'),
        ("src", "url(a.woff2) tech(unknown-tech)"),
        ("src", "local(serif)"),
        ("src", "inherit"),
        ("font-style", "oblique 91deg"),
        ("font-style", "oblique -91deg"),
        ("font-style", "oblique 10deg 20deg 30deg"),
        ("font-weight", "bolder"),
        ("font-weight", "lighter"),
        ("font-weight", "0"),
        ("font-weight", "1001"),
        ("font-weight", "100 200 300"),
        ("font-width", "-10%"),
        ("unicode-range", "U+500-400"),
        ("unicode-range", "U+??????"),
        ("unicode-range", "not-a-range"),
        ("font-display", "none"),
        ("ascent-override", "-5%"),
        ("size-adjust", "-1%"),
        ("size-adjust", "normal"),
        ("unknown-descriptor", "1"),
        ("font-display", "var(--x)"),
    ],
)
def test_font_face_descriptor_invalid(name, value):
    assert properties.parse_font_face_descriptor(name, value) is None


def test_font_face_rule_parsing_and_nesting():
    sheet = css.parse_stylesheet(
        """
        @font-face {
            font-family: A;
            src: url(a.woff2) !important;
            src: url(b.woff2);
            font-weight: 100 900;
            font-weight: invalid;
            bogus: 1;
        }
        @font-face { font-family: MissingSrc; }
        @media screen {
            @font-face { font-family: InMedia; src: url(m.woff2); }
        }
        @supports (display: grid) {
            @layer base {
                @font-face { font-family: InLayer; src: url(l.woff2); }
            }
        }
        .card {
            @font-face { font-family: Nested; src: url(n.woff2); }
        }
        """
    )
    assert isinstance(sheet.rules[0], css.FontFaceRule)
    assert sheet.rules[0].descriptors["font-family"] == "A"
    assert sheet.rules[0].descriptors["src"] == (
        values.FontSrcUrl(values.URL("b.woff2"), None, ()),
    )
    assert sheet.rules[0].descriptors["font-weight"] == values.FontDescriptorRange(
        100.0, 900.0
    )
    # Missing src is kept in stylesheet, but excluded by StyleResolver.font_faces().
    assert isinstance(sheet.rules[1], css.FontFaceRule)
    assert "src" not in sheet.rules[1].descriptors
    # Nested @font-face inside a style rule stays a raw AtRule.
    assert isinstance(sheet.rules[4].rules[0], parser.AtRule)


def test_style_resolver_font_faces_precedence_and_conditions():
    ua = css.parse_stylesheet(
        "@font-face { font-family: UI; src: url(ua.woff2); }",
        origin=Origin.USER_AGENT,
    )
    author = css.parse_stylesheet(
        """
        @layer base, theme;
        @layer theme {
            @font-face { font-family: Sans; src: url(theme.woff2); }
        }
        @layer base {
            @font-face { font-family: Sans; src: url(base.woff2); }
        }
        @font-face { font-family: Sans; src: url(unlayered-1.woff2); }
        @font-face { font-family: Sans; src: url(unlayered-2.woff2); }
        @media (min-width: 99999px) {
            @font-face { font-family: Sans; src: url(false-media.woff2); }
        }
        @font-face { font-family: Incomplete; }
        """,
        origin=Origin.AUTHOR,
    )
    resolver = StyleResolver(user_agent=ua, author=author)
    sans = resolver.font_faces("sans")
    assert [r.descriptors["src"][0].url.value for r in sans] == [
        "unlayered-2.woff2",
        "unlayered-1.woff2",
        "theme.woff2",
        "base.woff2",
    ]
    all_faces = resolver.font_faces()
    assert len(all_faces) == 5
    assert all_faces[-1].descriptors["src"][0].url.value == "ua.woff2"
    assert resolver.font_faces("Incomplete") == ()


def test_font_face_serialization_round_trip():
    source = (
        '@font-face { font-family: "My Sans"; '
        'src: url("a.woff2") format(woff2) tech(variations, color-colrv0), local("Arial"); '
        "font-style: oblique 10deg 20deg; font-weight: 300 700; "
        "font-stretch: 75% 125%; unicode-range: U+20-7E, U+400-4FF; "
        'font-display: swap; font-feature-settings: "liga"; '
        'font-variation-settings: "wght" 500; font-language-override: "ENG"; '
        "ascent-override: 90%; descent-override: 20%; line-gap-override: 0%; "
        "size-adjust: 105%; }"
    )
    (rule,) = css.parse_stylesheet(source).rules
    text = serialize.serialize_rule(rule)
    (reparsed,) = css.parse_stylesheet(text).rules
    assert reparsed.descriptors == rule.descriptors
    assert serialize.serialize_rule(reparsed) == text

    # include_unsupported keeps unknown and !important declarations.
    raw_source = (
        "@font-face { font-family: X; bogus: 1; src: url(x.woff2) !important; "
        "src: url(y.woff2); }"
    )
    (raw_rule,) = css.parse_stylesheet(raw_source).rules
    with_unsup = serialize.serialize_rule(raw_rule, include_unsupported=True)
    assert "bogus: 1;" in with_unsup
    assert "src: url(x.woff2) !important;" in with_unsup
    assert 'src: url("y.woff2");' in with_unsup


def test_font_face_src_retains_declaring_sheet_base():
    sheet = css.parse_stylesheet(
        '@font-face {font-family: A; src: local("A"), url(fonts/a.woff)}',
        base_url="https://example.test/css/site.css",
    )
    src = sheet.rules[0].descriptors["src"]
    assert src[1].url.base == "https://example.test/css/site.css"
