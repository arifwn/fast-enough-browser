"""Tests for dom.parse_bytes, Document.character_set, and HTML encoding sniffing."""

import codecs
import time

import pytest

from fastenough import dom
from fastenough.dom.html.encoding import extract_charset_from_meta, prescan_encoding


def test_document_character_set_defaults():
    doc = dom.parse("<p>hello</p>")
    assert doc.character_set == "UTF-8"
    assert doc.clone().character_set == "UTF-8"
    assert dom.Document().character_set == "UTF-8"


def test_parse_bytes_bom_overrides_transport_and_meta():
    html = '<meta charset="windows-1252"><p>é</p>'

    doc_utf8 = dom.parse_bytes(
        codecs.BOM_UTF8 + html.encode("utf-8"),
        transport_encoding="iso-8859-2",
    )
    assert doc_utf8.character_set == "UTF-8"
    assert doc_utf8.query_selector("p").text_content == "é"

    doc_le = dom.parse_bytes(
        codecs.BOM_UTF16_LE + html.encode("utf-16-le"),
        transport_encoding="utf-8",
    )
    assert doc_le.character_set == "UTF-16LE"
    assert doc_le.query_selector("p").text_content == "é"

    doc_be = dom.parse_bytes(
        codecs.BOM_UTF16_BE + html.encode("utf-16-be"),
        transport_encoding="utf-8",
    )
    assert doc_be.character_set == "UTF-16BE"
    assert doc_be.query_selector("p").text_content == "é"


def test_parse_bytes_transport_overrides_meta_and_default():
    # Byte 0xE9 is 'é' in windows-1252, 'щ' in ISO-8859-5
    raw = b'<meta charset="windows-1252"><p>\xe9</p>'
    doc = dom.parse_bytes(raw, transport_encoding="ISO-8859-5")
    assert doc.character_set == "ISO-8859-5"
    assert doc.query_selector("p").text_content == "щ"


def test_parse_bytes_invalid_transport_falls_back_to_prescan():
    raw = b'<meta charset="utf-8"><p>\xc3\xa9</p>'
    doc = dom.parse_bytes(raw, transport_encoding="not-a-real-encoding")
    assert doc.character_set == "UTF-8"
    assert doc.query_selector("p").text_content == "é"


def test_prescan_meta_variants_and_substitutions():
    assert prescan_encoding(b'<meta charset="utf-8">') == "UTF-8"
    assert (
        prescan_encoding(
            b'<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-2">'
        )
        == "ISO-8859-2"
    )
    # UTF-16 and x-user-defined substitutions in prescan
    assert prescan_encoding(b'<meta charset="utf-16le">') == "UTF-8"
    assert prescan_encoding(b'<meta charset="utf-16be">') == "UTF-8"
    assert prescan_encoding(b'<meta charset="x-user-defined">') == "windows-1252"
    # Comments are skipped
    assert (
        prescan_encoding(b'<!-- <meta charset="iso-8859-5"> --><meta charset="utf-8">')
        == "UTF-8"
    )
    # XML declaration fallback when prescan finds no meta
    assert (
        prescan_encoding(b'<?xml version="1.0" encoding="iso-8859-2"?>') == "ISO-8859-2"
    )
    # UTF-16 XML declaration
    assert prescan_encoding(b"<?xml".decode("ascii").encode("utf-16-le")) == "UTF-16LE"
    assert prescan_encoding(b"<?xml".decode("ascii").encode("utf-16-be")) == "UTF-16BE"


def test_extract_charset_from_meta():
    assert extract_charset_from_meta("text/html; charset=utf-8") == "UTF-8"
    assert (
        extract_charset_from_meta("text/html; CHARSET='iso-8859-2'; x=1")
        == "ISO-8859-2"
    )
    assert extract_charset_from_meta('text/html; charset="latin1"') == "windows-1252"
    assert extract_charset_from_meta("text/html; charset=") is None
    assert extract_charset_from_meta('text/html; charset="unclosed') is None


def test_reparse_when_meta_is_past_1024_bytes():
    padding = b"<!-- " + b"x" * 1100 + b" -->"
    # Byte 0xE9 in ISO-8859-5 is 'щ' (not 'é' from default windows-1252).
    raw = padding + b'<head><meta charset="iso-8859-5"></head><body><p>\xe9</p></body>'
    doc = dom.parse_bytes(raw)
    assert doc.character_set == "ISO-8859-5"
    assert doc.query_selector("p").text_content == "щ"


def test_reparse_via_http_equiv_past_1024_bytes():
    padding = b"<!-- " + b"x" * 1100 + b" -->"
    raw = (
        padding
        + b'<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8"></head>'
        b"<body><p>\xc3\xa9</p></body>"
    )
    doc = dom.parse_bytes(raw)
    assert doc.character_set == "UTF-8"
    assert doc.query_selector("p").text_content == "é"


def test_unknown_meta_charset_falls_through_to_http_equiv():
    # HTML 13.2.6.4.4: the charset branch applies only when the attribute
    # names an encoding; "otherwise" the http-equiv form is checked.
    head = (
        b'<meta charset="bogus" http-equiv="content-type"'
        b' content="text/html; charset=utf-8">'
    )
    document = dom.parse_bytes(head + b" " * 1100 + b"\xc3\xa9")
    assert document.character_set == "UTF-8"
    assert document.document_element.text_content.endswith("\u00e9")


def test_matching_meta_locks_confidence_and_ignores_later_meta():
    padding = b"<!-- " + b"x" * 1100 + b" -->"
    # Default is windows-1252; first meta confirms windows-1252 (confidence -> certain),
    # so second meta declaring utf-8 must NOT trigger a re-parse.
    raw = (
        padding + b'<head><meta charset="windows-1252"><meta charset="utf-8"></head>'
        b"<body><p>\xe9</p></body>"
    )
    doc = dom.parse_bytes(raw)
    assert doc.character_set == "windows-1252"
    assert doc.query_selector("p").text_content == "é"


def test_conflicting_metas_reparse_at_most_once():
    padding = b"<!-- " + b"x" * 1100 + b" -->"
    raw = (
        padding + b'<head><meta charset="iso-8859-5"><meta charset="utf-8"></head>'
        b"<body><p>\xe9</p></body>"
    )
    doc = dom.parse_bytes(raw)
    assert doc.character_set == "ISO-8859-5"
    assert doc.query_selector("p").text_content == "щ"


def test_parse_bytes_errors_and_buffer_types():
    with pytest.raises(TypeError):
        dom.parse_bytes("<p>hi</p>")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="unknown default encoding"):
        dom.parse_bytes(b"<p>hi</p>", default_encoding="bogus")

    doc = dom.parse_bytes(memoryview(b'<meta charset="utf-8"><p>\xc3\xa9</p>'))
    assert doc.character_set == "UTF-8"
    assert doc.query_selector("p").text_content == "é"


@pytest.mark.slow
def test_10mb_prescan_stops_at_1024_and_reparses_once():
    # 10 MB of comments before a meta tag: prescan must stop at 1024 bytes,
    # and the parse + single re-parse must finish in linear time.
    block = b"<!-- " + b"a" * 1000 + b" -->"
    big = block * (10 * 1024 * 1024 // len(block))
    raw = (
        big
        + b'<head><meta charset="utf-8"><meta charset="iso-8859-5"></head><p>\xc3\xa9</p>'
    )

    t0 = time.monotonic()
    assert prescan_encoding(raw) is None
    prescan_elapsed = time.monotonic() - t0
    assert prescan_elapsed < 0.05

    t1 = time.monotonic()
    doc = dom.parse_bytes(raw)
    parse_elapsed = time.monotonic() - t1
    assert doc.character_set == "UTF-8"
    assert doc.query_selector("p").text_content == "é"
    assert parse_elapsed < 5.0
