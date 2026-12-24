"""WHATWG Encoding Standard: labels, BOM sniffing, and byte decoding.

Implements the label table (`get_encoding`), BOM sniffing (`bom_sniff`),
and replacement-mode byte decoding (`decode`, `decode_with_bom`,
`utf8_decode`, `utf8_decode_without_bom`) from
https://encoding.spec.whatwg.org/ using only the Python standard library.

Multi-byte codec mapping and known differences from the Encoding Standard:

- ``GBK`` and ``gb18030`` -> Python ``gb18030``:
  In the Encoding Standard, ``GBK`` uses the ``gb18030`` decoder. Python's
  ``gb18030`` codec leaves a standalone ``0x80`` byte unmapped, so it is
  decoded through the ``fastenough.gb18030`` error handler, which turns
  exactly that one-byte error into ``U+20AC`` as the standard's decoder
  does (Windows GBK pages use it for the euro sign). It may differ on a few GB18030-2022 / PUA code points,
  and may count replacement characters differently on some invalid 4-byte
  sequences.
- ``EUC-KR`` -> Python ``cp949``:
  Matches the WHATWG ``euc-kr`` index (Unified Hangul Code). Minor
  differences may exist on invalid lead/trail error recovery counts.
- ``Big5`` -> Python ``big5hkscs``:
  Closest standard-library codec to the WHATWG ``big5`` index; a small
  number of HKSCS extensions and the two-code-point expansions in the
  WHATWG index (pointers 1133, 1135, 1164, 1166) are not adjusted.
- ``Shift_JIS`` -> Python ``cp932``:
  Matches ASCII-backslash/tilde and ``0x80`` passthrough, and covers NEC/IBM
  extensions, though ``cp932`` also maps some vendor-specific code points
  outside the WHATWG ``jis0208`` index and differs on half-width katakana /
  invalid-trail error recovery.
- ``EUC-JP`` -> Python ``euc-jp``:
  Standard-library ``euc-jp`` covers JIS X 0208 and JIS X 0212 (``0x8F``
  3-byte sequences, which WHATWG ``euc-jp`` treats as errors); some
  error-recovery and NEC/IBM extension mappings differ.
- ``ISO-2022-JP`` -> Python ``iso2022_jp``:
  Python's ``iso2022_jp`` does not support the ``ESC ( I`` half-width
  katakana state or Roman-state ``0x5C``/``0x7E`` to yen/overline, and
  error-recovery replacement counts can differ.
"""

from __future__ import annotations

import codecs
from typing import Protocol

__all__ = [
    "IncrementalDecoder",
    "bom_sniff",
    "decode",
    "decode_with_bom",
    "encode",
    "get_encoding",
    "incremental_decoder",
    "utf8_decode",
    "utf8_decode_without_bom",
]

# The label table (_ENCODING_LABELS) and the single-byte tables
# (_SINGLE_BYTE_TABLES) below are taken from the WHATWG Encoding Standard,
# https://encoding.spec.whatwg.org/.
#
# Copyright (c) WHATWG (Apple, Google, Mozilla, Microsoft).
#
# The Encoding Standard is licensed under the Creative Commons Attribution 4.0
# International License, https://creativecommons.org/licenses/by/4.0/. To the
# extent portions of it are incorporated into source code, those portions are
# licensed under the BSD 3-Clause License, which covers those two tables.
#
# BSD 3-Clause License
#
# Copyright (c) WHATWG (Apple, Google, Mozilla, Microsoft)
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright
#    notice, this list of conditions and the following disclaimer in the
#    documentation and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its
#    contributors may be used to endorse or promote products derived from
#    this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

_ASCII_WHITESPACE = "\t\n\x0c\r "

# 40 encodings and all their labels from Encoding Standard §4.2.
_ENCODING_LABELS = {
    "UTF-8": (
        "unicode-1-1-utf-8",
        "unicode11utf8",
        "unicode20utf8",
        "utf-8",
        "utf8",
        "x-unicode20utf8",
    ),
    "IBM866": ("866", "cp866", "csibm866", "ibm866"),
    "ISO-8859-2": (
        "csisolatin2",
        "iso-8859-2",
        "iso-ir-101",
        "iso8859-2",
        "iso88592",
        "iso_8859-2",
        "iso_8859-2:1987",
        "l2",
        "latin2",
    ),
    "ISO-8859-3": (
        "csisolatin3",
        "iso-8859-3",
        "iso-ir-109",
        "iso8859-3",
        "iso88593",
        "iso_8859-3",
        "iso_8859-3:1988",
        "l3",
        "latin3",
    ),
    "ISO-8859-4": (
        "csisolatin4",
        "iso-8859-4",
        "iso-ir-110",
        "iso8859-4",
        "iso88594",
        "iso_8859-4",
        "iso_8859-4:1988",
        "l4",
        "latin4",
    ),
    "ISO-8859-5": (
        "csisolatincyrillic",
        "cyrillic",
        "iso-8859-5",
        "iso-ir-144",
        "iso8859-5",
        "iso88595",
        "iso_8859-5",
        "iso_8859-5:1988",
    ),
    "ISO-8859-6": (
        "arabic",
        "asmo-708",
        "csiso88596e",
        "csiso88596i",
        "csisolatinarabic",
        "ecma-114",
        "iso-8859-6",
        "iso-8859-6-e",
        "iso-8859-6-i",
        "iso-ir-127",
        "iso8859-6",
        "iso88596",
        "iso_8859-6",
        "iso_8859-6:1987",
    ),
    "ISO-8859-7": (
        "csisolatingreek",
        "ecma-118",
        "elot_928",
        "greek",
        "greek8",
        "iso-8859-7",
        "iso-ir-126",
        "iso8859-7",
        "iso88597",
        "iso_8859-7",
        "iso_8859-7:1987",
        "sun_eu_greek",
    ),
    "ISO-8859-8": (
        "csiso88598e",
        "csisolatinhebrew",
        "hebrew",
        "iso-8859-8",
        "iso-8859-8-e",
        "iso-ir-138",
        "iso8859-8",
        "iso88598",
        "iso_8859-8",
        "iso_8859-8:1988",
        "visual",
    ),
    "ISO-8859-8-I": ("csiso88598i", "iso-8859-8-i", "logical"),
    "ISO-8859-10": (
        "csisolatin6",
        "iso-8859-10",
        "iso-ir-157",
        "iso8859-10",
        "iso885910",
        "l6",
        "latin6",
    ),
    "ISO-8859-13": ("iso-8859-13", "iso8859-13", "iso885913"),
    "ISO-8859-14": ("iso-8859-14", "iso8859-14", "iso885914"),
    "ISO-8859-15": (
        "csisolatin9",
        "iso-8859-15",
        "iso8859-15",
        "iso885915",
        "iso_8859-15",
        "l9",
    ),
    "ISO-8859-16": ("iso-8859-16",),
    "KOI8-R": ("cskoi8r", "koi", "koi8", "koi8-r", "koi8_r"),
    "KOI8-U": ("koi8-ru", "koi8-u"),
    "macintosh": ("csmacintosh", "mac", "macintosh", "x-mac-roman"),
    "windows-874": (
        "dos-874",
        "iso-8859-11",
        "iso8859-11",
        "iso885911",
        "tis-620",
        "windows-874",
    ),
    "windows-1250": ("cp1250", "windows-1250", "x-cp1250"),
    "windows-1251": ("cp1251", "windows-1251", "x-cp1251"),
    "windows-1252": (
        "ansi_x3.4-1968",
        "ascii",
        "cp1252",
        "cp819",
        "csisolatin1",
        "ibm819",
        "iso-8859-1",
        "iso-ir-100",
        "iso8859-1",
        "iso88591",
        "iso_8859-1",
        "iso_8859-1:1987",
        "l1",
        "latin1",
        "us-ascii",
        "windows-1252",
        "x-cp1252",
    ),
    "windows-1253": ("cp1253", "windows-1253", "x-cp1253"),
    "windows-1254": (
        "cp1254",
        "csisolatin5",
        "iso-8859-9",
        "iso-ir-148",
        "iso8859-9",
        "iso88599",
        "iso_8859-9",
        "iso_8859-9:1989",
        "l5",
        "latin5",
        "windows-1254",
        "x-cp1254",
    ),
    "windows-1255": ("cp1255", "windows-1255", "x-cp1255"),
    "windows-1256": ("cp1256", "windows-1256", "x-cp1256"),
    "windows-1257": ("cp1257", "windows-1257", "x-cp1257"),
    "windows-1258": ("cp1258", "windows-1258", "x-cp1258"),
    "x-mac-cyrillic": ("x-mac-cyrillic", "x-mac-ukrainian"),
    "GBK": (
        "chinese",
        "csgb2312",
        "csiso58gb231280",
        "gb2312",
        "gb_2312",
        "gb_2312-80",
        "gbk",
        "iso-ir-58",
        "x-gbk",
    ),
    "gb18030": ("gb18030",),
    "Big5": ("big5", "big5-hkscs", "cn-big5", "csbig5", "x-x-big5"),
    "EUC-JP": ("cseucpkdfmtjapanese", "euc-jp", "x-euc-jp"),
    "ISO-2022-JP": ("csiso2022jp", "iso-2022-jp"),
    "Shift_JIS": (
        "csshiftjis",
        "ms932",
        "ms_kanji",
        "shift-jis",
        "shift_jis",
        "sjis",
        "windows-31j",
        "x-sjis",
    ),
    "EUC-KR": (
        "cseuckr",
        "csksc56011987",
        "euc-kr",
        "iso-ir-149",
        "korean",
        "ks_c_5601-1987",
        "ks_c_5601-1989",
        "ksc5601",
        "ksc_5601",
        "windows-949",
    ),
    "replacement": (
        "csiso2022kr",
        "hz-gb-2312",
        "iso-2022-cn",
        "iso-2022-cn-ext",
        "iso-2022-kr",
        "replacement",
    ),
    "UTF-16BE": ("unicodefffe", "utf-16be"),
    "UTF-16LE": (
        "csunicode",
        "iso-10646-ucs-2",
        "ucs-2",
        "unicode",
        "unicodefeff",
        "utf-16",
        "utf-16le",
    ),
    "x-user-defined": ("x-user-defined",),
}

_LABELS = {label: name for name, labels in _ENCODING_LABELS.items() for label in labels}

_ASCII_PREFIX = "".join(chr(i) for i in range(128))

# Single-byte encodings whose WHATWG index differs from Python's stdlib codec.
# Each entry is the 128-character table for bytes 0x80..0xFF.
_SINGLE_BYTE_TABLES = {
    name: _ASCII_PREFIX + upper
    for name, upper in {
        "KOI8-U": (
            "\u2500\u2502\u250c\u2510\u2514\u2518\u251c\u2524\u252c\u2534\u253c\u2580\u2584\u2588\u258c\u2590\u2591\u2592\u2593\u2320\u25a0\u2219\u221a\u2248\u2264\u2265\xa0\u2321\xb0\xb2\xb7\xf7"
            "\u2550\u2551\u2552\u0451\u0454\u2554\u0456\u0457\u2557\u2558\u2559\u255a\u255b\u0491\u045e\u255e\u255f\u2560\u2561\u0401\u0404\u2563\u0406\u0407\u2566\u2567\u2568\u2569\u256a\u0490\u040e\xa9"
            "\u044e\u0430\u0431\u0446\u0434\u0435\u0444\u0433\u0445\u0438\u0439\u043a\u043b\u043c\u043d\u043e\u043f\u044f\u0440\u0441\u0442\u0443\u0436\u0432\u044c\u044b\u0437\u0448\u044d\u0449\u0447\u044a"
            "\u042e\u0410\u0411\u0426\u0414\u0415\u0424\u0413\u0425\u0418\u0419\u041a\u041b\u041c\u041d\u041e\u041f\u042f\u0420\u0421\u0422\u0423\u0416\u0412\u042c\u042b\u0417\u0428\u042d\u0429\u0427\u042a"
        ),
        "windows-874": (
            "\u20ac\x81\x82\x83\x84\u2026\x86\x87\x88\x89\x8a\x8b\x8c\x8d\x8e\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\x98\x99\x9a\x9b\x9c\x9d\x9e\x9f"
            "\xa0\u0e01\u0e02\u0e03\u0e04\u0e05\u0e06\u0e07\u0e08\u0e09\u0e0a\u0e0b\u0e0c\u0e0d\u0e0e\u0e0f\u0e10\u0e11\u0e12\u0e13\u0e14\u0e15\u0e16\u0e17\u0e18\u0e19\u0e1a\u0e1b\u0e1c\u0e1d\u0e1e\u0e1f"
            "\u0e20\u0e21\u0e22\u0e23\u0e24\u0e25\u0e26\u0e27\u0e28\u0e29\u0e2a\u0e2b\u0e2c\u0e2d\u0e2e\u0e2f\u0e30\u0e31\u0e32\u0e33\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a\ufffd\ufffd\ufffd\ufffd\u0e3f"
            "\u0e40\u0e41\u0e42\u0e43\u0e44\u0e45\u0e46\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e\u0e4f\u0e50\u0e51\u0e52\u0e53\u0e54\u0e55\u0e56\u0e57\u0e58\u0e59\u0e5a\u0e5b\ufffd\ufffd\ufffd\ufffd"
        ),
        "windows-1250": (
            "\u20ac\x81\u201a\x83\u201e\u2026\u2020\u2021\x88\u2030\u0160\u2039\u015a\u0164\u017d\u0179\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\x98\u2122\u0161\u203a\u015b\u0165\u017e\u017a"
            "\xa0\u02c7\u02d8\u0141\xa4\u0104\xa6\xa7\xa8\xa9\u015e\xab\xac\xad\xae\u017b\xb0\xb1\u02db\u0142\xb4\xb5\xb6\xb7\xb8\u0105\u015f\xbb\u013d\u02dd\u013e\u017c"
            "\u0154\xc1\xc2\u0102\xc4\u0139\u0106\xc7\u010c\xc9\u0118\xcb\u011a\xcd\xce\u010e\u0110\u0143\u0147\xd3\xd4\u0150\xd6\xd7\u0158\u016e\xda\u0170\xdc\xdd\u0162\xdf"
            "\u0155\xe1\xe2\u0103\xe4\u013a\u0107\xe7\u010d\xe9\u0119\xeb\u011b\xed\xee\u010f\u0111\u0144\u0148\xf3\xf4\u0151\xf6\xf7\u0159\u016f\xfa\u0171\xfc\xfd\u0163\u02d9"
        ),
        "windows-1251": (
            "\u0402\u0403\u201a\u0453\u201e\u2026\u2020\u2021\u20ac\u2030\u0409\u2039\u040a\u040c\u040b\u040f\u0452\u2018\u2019\u201c\u201d\u2022\u2013\u2014\x98\u2122\u0459\u203a\u045a\u045c\u045b\u045f"
            "\xa0\u040e\u045e\u0408\xa4\u0490\xa6\xa7\u0401\xa9\u0404\xab\xac\xad\xae\u0407\xb0\xb1\u0406\u0456\u0491\xb5\xb6\xb7\u0451\u2116\u0454\xbb\u0458\u0405\u0455\u0457"
            "\u0410\u0411\u0412\u0413\u0414\u0415\u0416\u0417\u0418\u0419\u041a\u041b\u041c\u041d\u041e\u041f\u0420\u0421\u0422\u0423\u0424\u0425\u0426\u0427\u0428\u0429\u042a\u042b\u042c\u042d\u042e\u042f"
            "\u0430\u0431\u0432\u0433\u0434\u0435\u0436\u0437\u0438\u0439\u043a\u043b\u043c\u043d\u043e\u043f\u0440\u0441\u0442\u0443\u0444\u0445\u0446\u0447\u0448\u0449\u044a\u044b\u044c\u044d\u044e\u044f"
        ),
        "windows-1252": (
            "\u20ac\x81\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152\x8d\u017d\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\u0161\u203a\u0153\x9d\u017e\u0178"
            "\xa0\xa1\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa\xab\xac\xad\xae\xaf\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xbb\xbc\xbd\xbe\xbf"
            "\xc0\xc1\xc2\xc3\xc4\xc5\xc6\xc7\xc8\xc9\xca\xcb\xcc\xcd\xce\xcf\xd0\xd1\xd2\xd3\xd4\xd5\xd6\xd7\xd8\xd9\xda\xdb\xdc\xdd\xde\xdf"
            "\xe0\xe1\xe2\xe3\xe4\xe5\xe6\xe7\xe8\xe9\xea\xeb\xec\xed\xee\xef\xf0\xf1\xf2\xf3\xf4\xf5\xf6\xf7\xf8\xf9\xfa\xfb\xfc\xfd\xfe\xff"
        ),
        "windows-1253": (
            "\u20ac\x81\u201a\u0192\u201e\u2026\u2020\u2021\x88\u2030\x8a\u2039\x8c\x8d\x8e\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\x98\u2122\x9a\u203a\x9c\x9d\x9e\x9f"
            "\xa0\u0385\u0386\xa3\xa4\xa5\xa6\xa7\xa8\xa9\ufffd\xab\xac\xad\xae\u2015\xb0\xb1\xb2\xb3\u0384\xb5\xb6\xb7\u0388\u0389\u038a\xbb\u038c\xbd\u038e\u038f"
            "\u0390\u0391\u0392\u0393\u0394\u0395\u0396\u0397\u0398\u0399\u039a\u039b\u039c\u039d\u039e\u039f\u03a0\u03a1\ufffd\u03a3\u03a4\u03a5\u03a6\u03a7\u03a8\u03a9\u03aa\u03ab\u03ac\u03ad\u03ae\u03af"
            "\u03b0\u03b1\u03b2\u03b3\u03b4\u03b5\u03b6\u03b7\u03b8\u03b9\u03ba\u03bb\u03bc\u03bd\u03be\u03bf\u03c0\u03c1\u03c2\u03c3\u03c4\u03c5\u03c6\u03c7\u03c8\u03c9\u03ca\u03cb\u03cc\u03cd\u03ce\ufffd"
        ),
        "windows-1254": (
            "\u20ac\x81\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152\x8d\x8e\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\u0161\u203a\u0153\x9d\x9e\u0178"
            "\xa0\xa1\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa\xab\xac\xad\xae\xaf\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xbb\xbc\xbd\xbe\xbf"
            "\xc0\xc1\xc2\xc3\xc4\xc5\xc6\xc7\xc8\xc9\xca\xcb\xcc\xcd\xce\xcf\u011e\xd1\xd2\xd3\xd4\xd5\xd6\xd7\xd8\xd9\xda\xdb\xdc\u0130\u015e\xdf"
            "\xe0\xe1\xe2\xe3\xe4\xe5\xe6\xe7\xe8\xe9\xea\xeb\xec\xed\xee\xef\u011f\xf1\xf2\xf3\xf4\xf5\xf6\xf7\xf8\xf9\xfa\xfb\xfc\u0131\u015f\xff"
        ),
        "windows-1255": (
            "\u20ac\x81\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\x8a\u2039\x8c\x8d\x8e\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\x9a\u203a\x9c\x9d\x9e\x9f"
            "\xa0\xa1\xa2\xa3\u20aa\xa5\xa6\xa7\xa8\xa9\xd7\xab\xac\xad\xae\xaf\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xf7\xbb\xbc\xbd\xbe\xbf"
            "\u05b0\u05b1\u05b2\u05b3\u05b4\u05b5\u05b6\u05b7\u05b8\u05b9\u05ba\u05bb\u05bc\u05bd\u05be\u05bf\u05c0\u05c1\u05c2\u05c3\u05f0\u05f1\u05f2\u05f3\u05f4\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd"
            "\u05d0\u05d1\u05d2\u05d3\u05d4\u05d5\u05d6\u05d7\u05d8\u05d9\u05da\u05db\u05dc\u05dd\u05de\u05df\u05e0\u05e1\u05e2\u05e3\u05e4\u05e5\u05e6\u05e7\u05e8\u05e9\u05ea\ufffd\ufffd\u200e\u200f\ufffd"
        ),
        "windows-1257": (
            "\u20ac\x81\u201a\x83\u201e\u2026\u2020\u2021\x88\u2030\x8a\u2039\x8c\xa8\u02c7\xb8\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\x98\u2122\x9a\u203a\x9c\xaf\u02db\x9f"
            "\xa0\ufffd\xa2\xa3\xa4\ufffd\xa6\xa7\xd8\xa9\u0156\xab\xac\xad\xae\xc6\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xf8\xb9\u0157\xbb\xbc\xbd\xbe\xe6"
            "\u0104\u012e\u0100\u0106\xc4\xc5\u0118\u0112\u010c\xc9\u0179\u0116\u0122\u0136\u012a\u013b\u0160\u0143\u0145\xd3\u014c\xd5\xd6\xd7\u0172\u0141\u015a\u016a\xdc\u017b\u017d\xdf"
            "\u0105\u012f\u0101\u0107\xe4\xe5\u0119\u0113\u010d\xe9\u017a\u0117\u0123\u0137\u012b\u013c\u0161\u0144\u0146\xf3\u014d\xf5\xf6\xf7\u0173\u0142\u015b\u016b\xfc\u017c\u017e\u02d9"
        ),
        "windows-1258": (
            "\u20ac\x81\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\x8a\u2039\u0152\x8d\x8e\x8f\x90\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\x9a\u203a\u0153\x9d\x9e\u0178"
            "\xa0\xa1\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa\xab\xac\xad\xae\xaf\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xbb\xbc\xbd\xbe\xbf"
            "\xc0\xc1\xc2\u0102\xc4\xc5\xc6\xc7\xc8\xc9\xca\xcb\u0300\xcd\xce\xcf\u0110\xd1\u0309\xd3\xd4\u01a0\xd6\xd7\xd8\xd9\xda\xdb\xdc\u01af\u0303\xdf"
            "\xe0\xe1\xe2\u0103\xe4\xe5\xe6\xe7\xe8\xe9\xea\xeb\u0301\xed\xee\xef\u0111\xf1\u0323\xf3\xf4\u01a1\xf6\xf7\xf8\xf9\xfa\xfb\xfc\u01b0\u20ab\xff"
        ),
        "x-user-defined": "".join(chr(0xF780 + i) for i in range(128)),
    }.items()
}

# Encodings whose stdlib codec matches the WHATWG index/spec.
_PYTHON_CODECS = {
    "UTF-8": "utf-8",
    "UTF-16BE": "utf-16-be",
    "UTF-16LE": "utf-16-le",
    "IBM866": "cp866",
    "ISO-8859-2": "iso-8859-2",
    "ISO-8859-3": "iso-8859-3",
    "ISO-8859-4": "iso-8859-4",
    "ISO-8859-5": "iso-8859-5",
    "ISO-8859-6": "iso-8859-6",
    "ISO-8859-7": "iso-8859-7",
    "ISO-8859-8": "iso-8859-8",
    "ISO-8859-8-I": "iso-8859-8",
    "ISO-8859-10": "iso-8859-10",
    "ISO-8859-13": "iso-8859-13",
    "ISO-8859-14": "iso-8859-14",
    "ISO-8859-15": "iso-8859-15",
    "ISO-8859-16": "iso-8859-16",
    "KOI8-R": "koi8-r",
    "macintosh": "mac-roman",
    "windows-1256": "cp1256",
    "x-mac-cyrillic": "mac-cyrillic",
    "GBK": "gb18030",
    "gb18030": "gb18030",
    "Big5": "big5hkscs",
    "EUC-JP": "euc-jp",
    "ISO-2022-JP": "iso2022_jp",
    "Shift_JIS": "cp932",
    "EUC-KR": "cp949",
}


# The error handler each codec decodes with; "replace" unless the codec
# needs a correction the standard requires.
_ERROR_HANDLERS = {"GBK": "fastenough.gb18030", "gb18030": "fastenough.gb18030"}


def _gb18030_errors(error):
    """Replacement mode for gb18030, except that a lone ``0x80`` byte is
    ``U+20AC`` (Encoding Standard, the gb18030 decoder's step for 0x80)."""
    if not isinstance(error, UnicodeDecodeError):
        raise error
    if error.end - error.start == 1 and error.object[error.start] == 0x80:
        return "\u20ac", error.end
    return "\ufffd", error.end


codecs.register_error("fastenough.gb18030", _gb18030_errors)


def encode(text: str, encoding: str) -> bytes:
    """Encode ``text``, writing what the encoding lacks as ``&#N;``.

    This is the encoder form submission uses: ``replacement``, UTF-16BE and
    UTF-16LE have UTF-8 as their output encoding. Legacy multi-byte encodings
    use the standard library codecs, which differ from the Encoding Standard's
    indexes in a few code points.
    """
    canonical = encoding if encoding in _ENCODING_LABELS else get_encoding(encoding)
    if canonical is None:
        raise ValueError(f"unknown encoding: {encoding!r}")
    if canonical in ("replacement", "UTF-16BE", "UTF-16LE"):
        canonical = "UTF-8"
    table = _SINGLE_BYTE_TABLES.get(canonical)
    if table is not None:
        mapping = {ord(char): byte for byte, char in enumerate(table)}
        mapping.pop(0xFFFD, None)
        return codecs.charmap_encode(text, "xmlcharrefreplace", mapping)[0]
    # A lone surrogate has no encoding, not even in UTF-8.
    if canonical == "UTF-8":
        text = text.encode("utf-8", "replace").decode("utf-8")
    return text.encode(_PYTHON_CODECS[canonical], "xmlcharrefreplace")


def get_encoding(label: str) -> str | None:
    """Return the canonical WHATWG encoding name for ``label``, or ``None``.

    Leading and trailing ASCII whitespace is trimmed and matching is ASCII
    case-insensitive, per Encoding Standard §4.2.
    """
    if not isinstance(label, str):
        raise TypeError(f"encoding label must be str, not {type(label).__name__}")
    stripped = label.strip(_ASCII_WHITESPACE)
    if not stripped.isascii():
        return None
    return _LABELS.get(stripped.lower())


def bom_sniff(data: bytes | bytearray | memoryview) -> str | None:
    """Return ``'UTF-8'``, ``'UTF-16BE'``, ``'UTF-16LE'``, or ``None``."""
    _check_bytes(data)
    head = bytes(data[:3])
    if head.startswith(b"\xef\xbb\xbf"):
        return "UTF-8"
    if head.startswith(b"\xfe\xff"):
        return "UTF-16BE"
    if head.startswith(b"\xff\xfe"):
        return "UTF-16LE"
    return None


def decode(data: bytes | bytearray | memoryview, encoding: str) -> str:
    """Decode ``data`` using ``encoding`` with replacement error handling.

    ``encoding`` may be a canonical name or any WHATWG label; raises
    ``ValueError`` if unknown. Does not sniff or strip a BOM.
    """
    _check_bytes(data)
    canonical = encoding if encoding in _ENCODING_LABELS else get_encoding(encoding)
    if canonical is None:
        raise ValueError(f"unknown encoding: {encoding!r}")
    if canonical == "replacement":
        return "\ufffd" if len(data) else ""
    table = _SINGLE_BYTE_TABLES.get(canonical)
    if table is not None:
        return codecs.charmap_decode(data, "strict", table)[0]
    codec = _PYTHON_CODECS[canonical]
    errors = _ERROR_HANDLERS.get(canonical, "replace")
    return (
        bytes(data).decode(codec, errors=errors)
        if isinstance(data, memoryview)
        else data.decode(codec, errors=errors)
    )


class IncrementalDecoder(Protocol):
    """What :func:`incremental_decoder` returns."""

    def decode(self, data: bytes, final: bool = False) -> str:
        """The text of the next ``data``; ``final`` with the last."""


class _SingleByteDecoder:
    """The incremental decoder of an encoding that needs no state."""

    def __init__(self, table: str) -> None:
        self._table = table

    def decode(self, data: bytes, final: bool = False) -> str:
        return codecs.charmap_decode(data, "strict", self._table)[0]


class _ReplacementDecoder:
    """``replacement`` decodes any input to one U+FFFD."""

    def __init__(self) -> None:
        self._done = False

    def decode(self, data: bytes, final: bool = False) -> str:
        if self._done or not len(data):
            return ""
        self._done = True
        return "\ufffd"


class _BufferedDecoder:
    """Decodes everything at the end, for a codec that cannot resume.

    CPython's ISO-2022-JP incremental decoder raises on some input ("pending
    buffer overflow").
    """

    def __init__(self, encoding: str) -> None:
        self._encoding = encoding
        self._data = bytearray()

    def decode(self, data: bytes, final: bool = False) -> str:
        self._data += data
        return decode(self._data, self._encoding) if final else ""


def incremental_decoder(encoding: str) -> IncrementalDecoder:
    """A decoder of ``encoding`` for input that comes in chunks.

    Its ``decode(data, final=False)`` returns the text of ``data``, and the
    chunks of a whole input decode to what :func:`decode` returns for it, the
    last one given ``final=True``. ``encoding`` is as for :func:`decode`, and a
    BOM is not stripped.
    """
    canonical = encoding if encoding in _ENCODING_LABELS else get_encoding(encoding)
    if canonical is None:
        raise ValueError(f"unknown encoding: {encoding!r}")
    if canonical == "replacement":
        return _ReplacementDecoder()
    table = _SINGLE_BYTE_TABLES.get(canonical)
    if table is not None:
        return _SingleByteDecoder(table)
    if canonical == "ISO-2022-JP":
        return _BufferedDecoder(canonical)
    errors = _ERROR_HANDLERS.get(canonical, "replace")
    return codecs.getincrementaldecoder(_PYTHON_CODECS[canonical])(errors)


def decode_with_bom(
    data: bytes | bytearray | memoryview, fallback_encoding: str = "UTF-8"
) -> str:
    """Decode ``data`` per Encoding Standard ``decode`` (BOM overrides fallback)."""
    bom = bom_sniff(data)
    if bom is not None:
        offset = 3 if bom == "UTF-8" else 2
        payload = (
            memoryview(data)[offset:] if not isinstance(data, bytes) else data[offset:]
        )
        return decode(payload, bom)
    return decode(data, fallback_encoding)


def utf8_decode(data: bytes | bytearray | memoryview) -> str:
    """Decode ``data`` as UTF-8, stripping a leading UTF-8 BOM if present."""
    _check_bytes(data)
    if bytes(data[:3]) == b"\xef\xbb\xbf":
        payload = memoryview(data)[3:] if not isinstance(data, bytes) else data[3:]
        return decode(payload, "UTF-8")
    return decode(data, "UTF-8")


def utf8_decode_without_bom(data: bytes | bytearray | memoryview) -> str:
    """Decode ``data`` as UTF-8 without stripping any BOM."""
    return decode(data, "UTF-8")


def _check_bytes(data: object) -> None:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"expected bytes, bytearray, or memoryview, not {type(data).__name__}"
        )
