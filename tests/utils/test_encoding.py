"""Tests for fastenough.utils.encoding (WHATWG Encoding Standard)."""

import time
from pathlib import Path

import pytest

from fastenough.utils import encoding

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "encoding"

SINGLE_BYTE_INDEXES = [
    ("IBM866", "index-ibm866.txt"),
    ("ISO-8859-2", "index-iso-8859-2.txt"),
    ("ISO-8859-3", "index-iso-8859-3.txt"),
    ("ISO-8859-4", "index-iso-8859-4.txt"),
    ("ISO-8859-5", "index-iso-8859-5.txt"),
    ("ISO-8859-6", "index-iso-8859-6.txt"),
    ("ISO-8859-7", "index-iso-8859-7.txt"),
    ("ISO-8859-8", "index-iso-8859-8.txt"),
    ("ISO-8859-8-I", "index-iso-8859-8.txt"),
    ("ISO-8859-10", "index-iso-8859-10.txt"),
    ("ISO-8859-13", "index-iso-8859-13.txt"),
    ("ISO-8859-14", "index-iso-8859-14.txt"),
    ("ISO-8859-15", "index-iso-8859-15.txt"),
    ("ISO-8859-16", "index-iso-8859-16.txt"),
    ("KOI8-R", "index-koi8-r.txt"),
    ("KOI8-U", "index-koi8-u.txt"),
    ("macintosh", "index-macintosh.txt"),
    ("windows-874", "index-windows-874.txt"),
    ("windows-1250", "index-windows-1250.txt"),
    ("windows-1251", "index-windows-1251.txt"),
    ("windows-1252", "index-windows-1252.txt"),
    ("windows-1253", "index-windows-1253.txt"),
    ("windows-1254", "index-windows-1254.txt"),
    ("windows-1255", "index-windows-1255.txt"),
    ("windows-1256", "index-windows-1256.txt"),
    ("windows-1257", "index-windows-1257.txt"),
    ("windows-1258", "index-windows-1258.txt"),
    ("x-mac-cyrillic", "index-x-mac-cyrillic.txt"),
]


def _load_single_byte_index(filename):
    upper = ["\ufffd"] * 128
    for line in (DATA_DIR / filename).read_text(encoding="utf-8").split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        pointer_s, codepoint_s, *_ = stripped.split("\t")
        upper[int(pointer_s.strip())] = chr(int(codepoint_s.strip(), 16))
    return "".join(chr(i) for i in range(128)) + "".join(upper)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("utf-8", "UTF-8"),
        ("UTF8", "UTF-8"),
        (" \t\n\x0c\r utf-8 \r\n ", "UTF-8"),
        ("latin1", "windows-1252"),
        ("iso-8859-1", "windows-1252"),
        ("ISO_8859-1:1987", "windows-1252"),
        ("ascii", "windows-1252"),
        ("us-ascii", "windows-1252"),
        ("shift_jis", "Shift_JIS"),
        ("ms932", "Shift_JIS"),
        ("windows-31j", "Shift_JIS"),
        ("logical", "ISO-8859-8-I"),
        ("visual", "ISO-8859-8"),
        ("gb2312", "GBK"),
        ("gbk", "GBK"),
        ("gb18030", "gb18030"),
        ("big5", "Big5"),
        ("euc-kr", "EUC-KR"),
        ("ks_c_5601-1987", "EUC-KR"),
        ("iso-2022-kr", "replacement"),
        ("hz-gb-2312", "replacement"),
        ("replacement", "replacement"),
        ("utf-16", "UTF-16LE"),
        ("utf-16le", "UTF-16LE"),
        ("utf-16be", "UTF-16BE"),
        ("x-user-defined", "x-user-defined"),
        # Non-ASCII whitespace and non-ASCII case folding must not match.
        ("\u00a0utf-8", None),
        ("\x0butf-8", None),
        ("gb\u212a", None),  # Kelvin sign != 'k'
        ("unknown-encoding", None),
        ("", None),
    ],
)
def test_get_encoding(label, expected):
    assert encoding.get_encoding(label) == expected


def test_get_encoding_rejects_non_str():
    with pytest.raises(TypeError):
        encoding.get_encoding(b"utf-8")  # type: ignore[arg-type]


@pytest.mark.parametrize(("name", "index_file"), SINGLE_BYTE_INDEXES)
def test_single_byte_encoding_matches_whatwg_index(name, index_file):
    expected = _load_single_byte_index(index_file)
    all_bytes = bytes(range(256))
    assert encoding.decode(all_bytes, name) == expected


def test_x_user_defined_all_bytes():
    all_bytes = bytes(range(256))
    expected = "".join(
        chr(i) if i < 0x80 else chr(0xF780 + i - 0x80) for i in range(256)
    )
    assert encoding.decode(all_bytes, "x-user-defined") == expected


def test_replacement_decoder():
    assert encoding.decode(b"", "replacement") == ""
    assert encoding.decode(b"a", "replacement") == "\ufffd"
    assert encoding.decode(b"hello world", "replacement") == "\ufffd"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Valid ASCII + multi-byte
        (b"a\xc3\xa9\xe2\x82\xac\xf0\x9f\x98\x80", "aé€😀"),
        # Lone continuation bytes: one U+FFFD per byte
        (b"\x80\xbf", "\ufffd\ufffd"),
        # Truncated 2-byte, 3-byte, 4-byte followed by ASCII
        (b"\xc2a", "\ufffda"),
        (b"\xe2\x82a", "\ufffda"),
        (b"\xf0\x9f\x98a", "\ufffda"),
        # Overlong encodings: one U+FFFD per byte
        (b"\xc0\x80", "\ufffd\ufffd"),
        (b"\xc1\xbf", "\ufffd\ufffd"),
        (b"\xe0\x80\x80", "\ufffd\ufffd\ufffd"),
        (b"\xe0\x9f\xbf", "\ufffd\ufffd\ufffd"),
        (b"\xf0\x80\x80\x80", "\ufffd\ufffd\ufffd\ufffd"),
        (b"\xf0\x8f\xbf\xbf", "\ufffd\ufffd\ufffd\ufffd"),
        # UTF-16 surrogates in UTF-8: one U+FFFD per byte
        (b"\xed\xa0\x80", "\ufffd\ufffd\ufffd"),
        (b"\xed\xbf\xbf", "\ufffd\ufffd\ufffd"),
        # Out-of-range (> U+10FFFF): one U+FFFD per byte
        (b"\xf4\x90\x80\x80", "\ufffd\ufffd\ufffd\ufffd"),
        (b"\xf5\x80\x80\x80", "\ufffd\ufffd\ufffd\ufffd"),
        # Invalid lead bytes 0xF5..0xFF
        (b"\xf5\xfe\xff", "\ufffd\ufffd\ufffd"),
        # Truncated at EOF
        (b"\xe2\x82", "\ufffd"),
        (b"\xf0\x9f\x98", "\ufffd"),
    ],
)
def test_utf8_maximal_subpart_replacement(raw, expected):
    assert encoding.decode(raw, "UTF-8") == expected


def test_utf16_decoding_and_errors():
    assert encoding.decode(b"\x41\x00\xe9\x00", "UTF-16LE") == "Aé"
    assert encoding.decode(b"\x00\x41\x00\xe9", "UTF-16BE") == "Aé"
    # Odd trailing byte produces U+FFFD
    assert encoding.decode(b"\x41\x00\x42", "UTF-16LE") == "A\ufffd"
    # Lone surrogate produces U+FFFD
    assert encoding.decode(b"\x00\xd8\x41\x00", "UTF-16LE") == "\ufffdA"
    # Reversed surrogate pair
    assert encoding.decode(b"\x00\xdc\x00\xd8", "UTF-16LE") == "\ufffd\ufffd"
    # Non-BOM U+FEFF inside stream is preserved
    assert encoding.decode(b"\xff\xfe\x41\x00", "UTF-16LE") == "\ufeffA"


@pytest.mark.parametrize(
    ("enc", "raw", "expected"),
    [
        ("GBK", b"\xc4\xe3\xba\xc3", "你好"),
        ("gb18030", b"\x84\x31\xa4\x39", "\uffff"),
        # A lone 0x80 is the euro sign in the standard's gb18030 decoder,
        # while 0x80 as a trail byte stays part of its two-byte sequence.
        ("GBK", b"a\x80b", "a\u20acb"),
        ("gb18030", b"\x80\x80", "\u20ac\u20ac"),
        ("GBK", b"\x81\x80", "\u4e90"),
        ("GBK", b"\xfe", "\ufffd"),
        ("EUC-KR", b"\xbe\xc8\xb3\xe7", "안녕"),
        ("EUC-KR", b"\x81\x41", "갂"),
        ("Big5", b"\xa4\xa4\xa4\xe5", "中文"),
        ("Shift_JIS", b"\x82\xa0\\~", "あ\\~"),
        ("EUC-JP", b"\xa4\xa2\\~", "あ\\~"),
        ("ISO-2022-JP", b"\x1b$B$&\x1b(B", "う"),
    ],
)
def test_multibyte_encodings(enc, raw, expected):
    assert encoding.decode(raw, enc) == expected


def test_bom_wrappers_and_buffer_types():
    assert encoding.bom_sniff(b"\xef\xbb\xbfabc") == "UTF-8"
    assert encoding.bom_sniff(b"\xfe\xff\x00a") == "UTF-16BE"
    assert encoding.bom_sniff(b"\xff\xfe\x61\x00") == "UTF-16LE"
    assert encoding.bom_sniff(b"abc") is None

    # BOM overrides fallback
    assert encoding.decode_with_bom(b"\xef\xbb\xbf\xc3\xa9", "windows-1252") == "é"
    assert encoding.decode_with_bom(b"\xc3\xa9", "windows-1252") == "Ã©"
    assert encoding.decode_with_bom(b"\xff\xfe\xe9\x00", "UTF-8") == "é"
    assert encoding.decode_with_bom(b"\xfe\xff\x00\xe9", "UTF-8") == "é"

    # utf8_decode strips BOM, utf8_decode_without_bom preserves it
    assert encoding.utf8_decode(b"\xef\xbb\xbfhi") == "hi"
    assert encoding.utf8_decode_without_bom(b"\xef\xbb\xbfhi") == "\ufeffhi"

    # bytearray and memoryview accepted
    assert encoding.decode(bytearray(b"\x80"), "windows-1252") == "€"
    assert encoding.decode(memoryview(b"\x80"), "windows-1252") == "€"


def test_decode_errors():
    with pytest.raises(ValueError, match="unknown encoding"):
        encoding.decode(b"abc", "not-an-encoding")
    with pytest.raises(TypeError):
        encoding.decode("abc", "UTF-8")  # type: ignore[arg-type]


def test_10mb_linear_decode():
    payload = b"hello world \xc3\xa9 " * (10 * 1024 * 1024 // 15)
    t0 = time.monotonic()
    out_utf8 = encoding.decode(payload, "UTF-8")
    out_win = encoding.decode(payload, "windows-1252")
    out_rep = encoding.decode(payload, "replacement")
    elapsed = time.monotonic() - t0
    assert len(out_utf8) > 5_000_000
    assert len(out_win) == len(payload)
    assert out_rep == "\ufffd"
    assert elapsed < 2.0
