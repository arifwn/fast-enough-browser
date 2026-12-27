"""Rebuild the Unicode tables of the JavaScript regular expression engine.

Usage:

    python tools/update_js_unicode.py [--refresh]

Downloads the Unicode 17.0.0 files it needs from unicode.org (cached in the
system temporary directory, as ``tools/spec_section.py`` caches pages) and
writes the gzip files in ``src/fastenough/js/python/regexp/data/``. The
output depends only on the input files, so running it again changes nothing.

Formats (ASCII text, then gzip): a set of code points is a comma-separated
list of ``gap`` or ``gap.length`` in base 36, where ``gap`` counts the code
points skipped since the end of the previous range and ``length`` is the
number of further code points (``hi - lo``).

- ``properties.gz``: ``G name ranges`` (General_Category, short name),
  ``S name ranges`` (Script, long name), ``X name ranges``
  (Script_Extensions), ``B name ranges`` (binary property), and
  ``g alias name`` / ``s alias name`` (value aliases of gc and sc).
- ``case.gz``: ``F`` (simple case folding, statuses C and S) and ``U``
  (toUppercase of one code unit to one code unit, as Canonicalize without
  ``u`` uses it), each a list of ``from:to`` in base 36.
- ``strings.gz``: ``name strings``, the properties of strings, each string a
  ``-``-joined list of hexadecimal code points.
"""

from __future__ import annotations

import argparse
import gzip
import tempfile
import urllib.request
from pathlib import Path

VERSION = "17.0.0"
BASE = f"https://www.unicode.org/Public/{VERSION}/"
CACHE_DIR = Path(tempfile.gettempdir()) / f"fastenough-ucd-{VERSION}"
OUT = Path(__file__).resolve().parent.parent / "src/fastenough/js/python/regexp/data"
MAX_CODE_POINT = 0x10FFFF

# ECMA-262 table-binary-unicode-properties, without Any, ASCII and Assigned,
# which the engine computes, and the file each property comes from.
DERIVED_CORE = (
    "Alphabetic",
    "Case_Ignorable",
    "Cased",
    "Changes_When_Casefolded",
    "Changes_When_Casemapped",
    "Changes_When_Lowercased",
    "Changes_When_Titlecased",
    "Changes_When_Uppercased",
    "Default_Ignorable_Code_Point",
    "Grapheme_Base",
    "Grapheme_Extend",
    "ID_Continue",
    "ID_Start",
    "Lowercase",
    "Math",
    "Uppercase",
    "XID_Continue",
    "XID_Start",
)
PROP_LIST = (
    "ASCII_Hex_Digit",
    "Bidi_Control",
    "Dash",
    "Deprecated",
    "Diacritic",
    "Extender",
    "Hex_Digit",
    "IDS_Binary_Operator",
    "IDS_Trinary_Operator",
    "Ideographic",
    "Join_Control",
    "Logical_Order_Exception",
    "Noncharacter_Code_Point",
    "Pattern_Syntax",
    "Pattern_White_Space",
    "Quotation_Mark",
    "Radical",
    "Regional_Indicator",
    "Sentence_Terminal",
    "Soft_Dotted",
    "Terminal_Punctuation",
    "Unified_Ideograph",
    "Variation_Selector",
    "White_Space",
)
EMOJI = (
    "Emoji",
    "Emoji_Component",
    "Emoji_Modifier",
    "Emoji_Modifier_Base",
    "Emoji_Presentation",
    "Extended_Pictographic",
)
# ECMA-262 table-binary-unicode-properties-of-strings, without RGI_Emoji,
# which is their union.
SEQUENCES = (
    "Basic_Emoji",
    "Emoji_Keycap_Sequence",
    "RGI_Emoji_Modifier_Sequence",
    "RGI_Emoji_Flag_Sequence",
    "RGI_Emoji_Tag_Sequence",
    "RGI_Emoji_ZWJ_Sequence",
)


def fetch(path: str, refresh: bool) -> str:
    cached = CACHE_DIR / path.replace("/", "_")
    if refresh or not cached.exists():
        with urllib.request.urlopen(BASE + path, timeout=60) as response:
            data = response.read()
        CACHE_DIR.mkdir(exist_ok=True)
        cached.write_bytes(data)
    return cached.read_text(encoding="utf-8")


def records(text: str):
    """Yield the ``;``-separated fields of each data line."""
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            yield [field.strip() for field in line.split(";")]


def parse_range(field: str) -> tuple[int, int]:
    low, _, high = field.partition("..")
    return int(low, 16), int(high or low, 16)


def normalize(ranges) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for low, high in sorted(ranges):
        if result and low <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(result[-1][1], high))
        else:
            result.append((low, high))
    return result


def complement(ranges) -> list[tuple[int, int]]:
    result = []
    start = 0
    for low, high in normalize(ranges):
        if low > start:
            result.append((start, low - 1))
        start = high + 1
    if start <= MAX_CODE_POINT:
        result.append((start, MAX_CODE_POINT))
    return result


def base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    text = ""
    while True:
        number, digit = divmod(number, 36)
        text = digits[digit] + text
        if not number:
            return text


def encode(ranges) -> str:
    parts = []
    end = 0
    for low, high in normalize(ranges):
        gap = base36(low - end)
        parts.append(f"{gap}.{base36(high - low)}" if high > low else gap)
        end = high + 1
    return ",".join(parts)


def write(name: str, lines: list[str]) -> None:
    data = ("\n".join(lines) + "\n").encode("ascii")
    path = OUT / name
    # mtime=0 and no file name, so that the same input gives the same bytes.
    path.write_bytes(gzip.compress(data, 9, mtime=0))
    print(f"{path.name}: {path.stat().st_size} bytes")


def unicode_data(text: str):
    """Return (gc ranges by category, Bidi_Mirrored ranges, simple upper)."""
    categories: dict[str, list[tuple[int, int]]] = {}
    mirrored: list[tuple[int, int]] = []
    upper: dict[int, int] = {}
    first = 0
    for fields in records(text):
        code = int(fields[0], 16)
        if fields[1].endswith(", First>"):
            first = code
            continue
        low = first if fields[1].endswith(", Last>") else code
        categories.setdefault(fields[2], []).append((low, code))
        if fields[9] == "Y":
            mirrored.append((low, code))
        if fields[12]:
            upper[code] = int(fields[12], 16)
    everything = [r for ranges in categories.values() for r in ranges]
    categories["Cn"] = complement(everything)
    return categories, mirrored, upper


def binary_properties(refresh: bool) -> dict[str, list[tuple[int, int]]]:
    result: dict[str, list[tuple[int, int]]] = {}

    def collect(path: str, wanted) -> None:
        for fields in records(fetch(path, refresh)):
            if fields[1] in wanted:
                result.setdefault(fields[1], []).append(parse_range(fields[0]))

    collect("ucd/DerivedCoreProperties.txt", DERIVED_CORE)
    collect("ucd/PropList.txt", PROP_LIST)
    collect("ucd/emoji/emoji-data.txt", EMOJI)
    collect("ucd/DerivedNormalizationProps.txt", ("Changes_When_NFKC_Casefolded",))
    missing = {*DERIVED_CORE, *PROP_LIST, *EMOJI, "Changes_When_NFKC_Casefolded"}
    missing -= result.keys()
    if missing:
        raise SystemExit(f"properties not found: {sorted(missing)}")
    return result


def value_aliases(text: str):
    """Return ({gc alias: short name}, {script alias: long name})."""
    categories: dict[str, str] = {}
    scripts: dict[str, str] = {}
    for fields in records(text):
        if fields[0] == "gc":
            for alias in fields[1:]:
                categories[alias] = fields[1]
        elif fields[0] == "sc":
            for alias in fields[1:]:
                scripts[alias] = fields[2]
    return categories, scripts


def scripts_tables(refresh: bool, scripts: dict[str, str]):
    """Return (Script ranges, Script_Extensions ranges) by long name."""
    script: dict[str, list[tuple[int, int]]] = {name: [] for name in scripts.values()}
    for fields in records(fetch("ucd/Scripts.txt", refresh)):
        script[fields[1]].append(parse_range(fields[0]))
    listed = [r for ranges in script.values() for r in ranges]
    script["Unknown"] = complement(listed)

    # A code point listed in ScriptExtensions.txt has those scripts; any other
    # has just its Script value.
    explicit: list[tuple[int, int]] = []
    extensions: dict[str, list[tuple[int, int]]] = {name: [] for name in script}
    for fields in records(fetch("ucd/ScriptExtensions.txt", refresh)):
        span = parse_range(fields[0])
        explicit.append(span)
        for short in fields[1].split():
            extensions[scripts[short]].append(span)
    covered = normalize(explicit)
    for name, ranges in script.items():
        extensions[name].extend(subtract(normalize(ranges), covered))
    return script, extensions


def subtract(ranges, removed) -> list[tuple[int, int]]:
    result = []
    for low, high in ranges:
        for cut_low, cut_high in removed:
            if cut_high < low or cut_low > high:
                continue
            if cut_low > low:
                result.append((low, cut_low - 1))
            low = cut_high + 1
            if low > high:
                break
        if low <= high:
            result.append((low, high))
    return result


def case_tables(refresh: bool, simple_upper: dict[int, int]):
    folding = {}
    for fields in records(fetch("ucd/CaseFolding.txt", refresh)):
        if fields[1] in ("C", "S"):
            folding[int(fields[0], 16)] = int(fields[2], 16)

    # toUppercase of one code point: an unconditional SpecialCasing entry
    # overrides UnicodeData.txt (conditional entries have a fifth field).
    full = {code: [value] for code, value in simple_upper.items()}
    for fields in records(fetch("ucd/SpecialCasing.txt", refresh)):
        if len(fields) > 4 and fields[4]:
            continue
        full[int(fields[0], 16)] = [int(value, 16) for value in fields[3].split()]

    # sec-runtime-semantics-canonicalize-ch without HasEitherUnicodeFlag.
    upper = {}
    for code, mapped in full.items():
        if code > 0xFFFF or len(mapped) != 1 or mapped[0] > 0xFFFF:
            continue
        if code >= 128 and mapped[0] < 128:
            continue
        if mapped[0] != code:
            upper[code] = mapped[0]
    return folding, upper


def pairs(table: dict[int, int]) -> str:
    return " ".join(f"{base36(k)}:{base36(v)}" for k, v in sorted(table.items()))


def sequences(refresh: bool) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {name: [] for name in SEQUENCES}
    for path in ("emoji/emoji-sequences.txt", "emoji/emoji-zwj-sequences.txt"):
        for fields in records(fetch(path, refresh)):
            name = fields[1]
            if ".." in fields[0]:
                low, high = parse_range(fields[0])
                result[name].extend(f"{code:x}" for code in range(low, high + 1))
            else:
                codes = fields[0].split()
                result[name].append("-".join(f"{int(c, 16):x}" for c in codes))
    return result


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description="Rebuild the regexp Unicode tables.")
    parser.add_argument("--refresh", action="store_true", help="download again")
    refresh = parser.parse_args(argv).refresh

    categories, mirrored, simple_upper = unicode_data(
        fetch("ucd/UnicodeData.txt", refresh)
    )
    gc_aliases, sc_aliases = value_aliases(
        fetch("ucd/PropertyValueAliases.txt", refresh)
    )
    script, extensions = scripts_tables(refresh, sc_aliases)
    binary = binary_properties(refresh)
    binary["Bidi_Mirrored"] = mirrored

    OUT.mkdir(parents=True, exist_ok=True)
    lines = [f"G {name} {encode(r)}" for name, r in sorted(categories.items())]
    lines += [f"S {name} {encode(r)}" for name, r in sorted(script.items())]
    lines += [f"X {name} {encode(r)}" for name, r in sorted(extensions.items())]
    lines += [f"B {name} {encode(r)}" for name, r in sorted(binary.items())]
    lines += [f"g {alias} {name}" for alias, name in sorted(gc_aliases.items())]
    lines += [f"s {alias} {name}" for alias, name in sorted(sc_aliases.items())]
    write("properties.gz", lines)

    folding, upper = case_tables(refresh, simple_upper)
    write("case.gz", [f"F {pairs(folding)}", f"U {pairs(upper)}"])
    strings = sequences(refresh)
    write("strings.gz", [f"{name} {' '.join(v)}" for name, v in strings.items()])


if __name__ == "__main__":
    main()
