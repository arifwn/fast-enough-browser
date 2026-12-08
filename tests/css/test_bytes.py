"""Tests for CSS byte stream decoding and @charset fallback (CSS Syntax 3 §3.2)."""

import codecs
import time

import pytest

from fastenough import css
from fastenough.css.stylesheet import _decode_stylesheet_bytes


def _content_value(rule):
    return rule.declarations[0].value[0].value


def test_parse_stylesheet_bytes_bom_precedence():
    raw = codecs.BOM_UTF8 + b'@charset "iso-8859-5"; .a { content: "\xc3\xa9"; }'
    sheet = css.parse_stylesheet(
        raw,
        protocol_encoding="iso-8859-2",
        environment_encoding="iso-8859-5",
    )
    assert _content_value(sheet.rules[1]) == "\u00e9"

    raw_le = codecs.BOM_UTF16_LE + '.a { content: "é"; }'.encode("utf-16-le")
    sheet_le = css.parse_stylesheet(raw_le, protocol_encoding="iso-8859-2")
    assert _content_value(sheet_le.rules[0]) == "\u00e9"

    raw_be = codecs.BOM_UTF16_BE + '.a { content: "é"; }'.encode("utf-16-be")
    sheet_be = css.parse_stylesheet(raw_be, protocol_encoding="iso-8859-2")
    assert _content_value(sheet_be.rules[0]) == "\u00e9"


def test_parse_stylesheet_bytes_protocol_overrides_charset_and_env():
    # Byte 0xE9 is 'é' in iso-8859-2, 'щ' in iso-8859-5
    raw = b'@charset "iso-8859-5"; .a { content: "\xe9"; }'
    sheet = css.parse_stylesheet(
        raw,
        protocol_encoding="iso-8859-2",
        environment_encoding="utf-8",
    )
    assert _content_value(sheet.rules[1]) == "\u00e9"


def test_parse_stylesheet_bytes_charset_exact_pattern():
    # Exact pattern works
    raw = b'@charset "iso-8859-5"; .a { content: "\xe9"; }'
    sheet = css.parse_stylesheet(raw, environment_encoding="iso-8859-2")
    assert _content_value(sheet.rules[1]) == "щ"

    # Case mismatch, extra space, single quotes, space before ';', or >1024 bytes fail
    for bad in [
        b'@Charset "iso-8859-5"; .a { content: "\xe9"; }',
        b'@charset  "iso-8859-5"; .a { content: "\xe9"; }',
        b"@charset 'iso-8859-5'; .a { content: \"\xe9\"; }",
        b'@charset "iso-8859-5" ; .a { content: "\xe9"; }',
        b'@charset "' + b" " * 1020 + b'iso-8859-5"; .a { content: "\xe9"; }',
    ]:
        s = css.parse_stylesheet(bad, environment_encoding="iso-8859-2")
        assert _content_value(s.rules[-1]) == "\u00e9"


def test_parse_stylesheet_bytes_charset_utf16_becomes_utf8():
    raw = b'@charset "utf-16le"; .a { content: "\xc3\xa9"; }'
    sheet = css.parse_stylesheet(raw, environment_encoding="iso-8859-2")
    assert _content_value(sheet.rules[1]) == "\u00e9"


def test_parse_stylesheet_bytes_environment_and_utf8_default():
    raw = b'.a { content: "\xe9"; }'
    s_env = css.parse_stylesheet(raw, environment_encoding="iso-8859-5")
    assert _content_value(s_env.rules[0]) == "щ"

    s_default = css.parse_stylesheet(raw)
    assert _content_value(s_default.rules[0]) == "\ufffd"


def test_parse_stylesheet_rejects_invalid_source_type():
    with pytest.raises(TypeError, match="stylesheet source must be str or bytes"):
        css.parse_stylesheet(123)  # type: ignore[arg-type]


def test_import_inherits_environment_encoding_and_accepts_protocol_tuple():
    def loader(url):
        if url == "child.css":
            return b'.c { content: "\xe9"; }'
        if url == "proto.css":
            return (b'.p { content: "\xe9"; }', "iso-8859-2")
        if url == "bad_tuple.css":
            return (b"a {}", 42)
        return None

    # Root sheet declares iso-8859-5 via @charset; child.css inherits iso-8859-5,
    # while proto.css overrides with protocol_encoding="iso-8859-2".
    root = (
        b'@charset "iso-8859-5";'
        b'@import "child.css";'
        b'@import "proto.css";'
        b'@import "bad_tuple.css";'
    )
    sheet = css.parse_stylesheet(root, loader=loader)
    child_imp, proto_imp, bad_imp = sheet.rules[1], sheet.rules[2], sheet.rules[3]
    assert _content_value(child_imp.stylesheet.rules[0]) == "щ"
    assert _content_value(proto_imp.stylesheet.rules[0]) == "\u00e9"
    assert isinstance(bad_imp.load_error, TypeError)


def test_import_same_url_under_different_environment_encodings():
    # shared.css has no @charset, so its decoding depends on the importer's encoding.
    files = {
        "ru.css": b'@charset "iso-8859-5"; @import "shared.css";',
        "eu.css": b'@charset "iso-8859-2"; @import "shared.css";',
        "shared.css": b'.x { content: "\xe9"; }',
    }
    sheet = css.parse_stylesheet(
        '@import "ru.css"; @import "eu.css";',
        loader=files.get,
    )
    ru_shared = sheet.rules[0].stylesheet.rules[1].stylesheet
    eu_shared = sheet.rules[1].stylesheet.rules[1].stylesheet
    assert _content_value(ru_shared.rules[0]) == "щ"
    assert _content_value(eu_shared.rules[0]) == "\u00e9"


def test_10mb_css_bytes_linear():
    rule = b'.a { content: "\xc3\xa9"; }\n'
    raw = b'@charset "utf-8";\n' + rule * (10 * 1024 * 1024 // len(rule))
    t0 = time.monotonic()
    text, enc = _decode_stylesheet_bytes(raw)
    elapsed = time.monotonic() - t0
    assert enc == "UTF-8"
    assert len(text) > 5_000_000
    assert elapsed < 2.0
