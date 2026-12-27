"""The Unicode 17.0.0 tables in ``data/``, loaded on first use.

``tools/update_js_unicode.py`` writes them and documents their formats.
"""

from __future__ import annotations

import gzip
from functools import cache
from importlib.resources import files

from fastenough.js.python.regexp.charset import CharSet

__all__ = [
    "STRING_PROPERTIES",
    "binary_property",
    "case_folding",
    "case_folding_classes",
    "category",
    "category_alias",
    "script",
    "script_alias",
    "script_extensions",
    "string_property",
    "uppercase",
    "uppercase_classes",
]

_GROUPS = {
    "L": ("Ll", "Lm", "Lo", "Lt", "Lu"),
    "LC": ("Ll", "Lt", "Lu"),
    "M": ("Mc", "Me", "Mn"),
    "N": ("Nd", "Nl", "No"),
    "P": ("Pc", "Pd", "Pe", "Pf", "Pi", "Po", "Ps"),
    "S": ("Sc", "Sk", "Sm", "So"),
    "Z": ("Zl", "Zp", "Zs"),
    "C": ("Cc", "Cf", "Cn", "Co", "Cs"),
}

STRING_PROPERTIES = frozenset(
    (
        "Basic_Emoji",
        "Emoji_Keycap_Sequence",
        "RGI_Emoji_Modifier_Sequence",
        "RGI_Emoji_Flag_Sequence",
        "RGI_Emoji_Tag_Sequence",
        "RGI_Emoji_ZWJ_Sequence",
        "RGI_Emoji",
    )
)


def _read(name: str) -> str:
    packed = files("fastenough.js.python.regexp") / "data" / name
    return gzip.decompress(packed.read_bytes()).decode("ascii")


@cache
def _properties() -> dict[tuple[str, str], str]:
    """(line kind, name) to the undecoded rest of the line."""
    table = {}
    for line in _read("properties.gz").splitlines():
        kind, name, *rest = line.split(" ")
        table[kind, name] = rest[0] if rest else ""
    return table


@cache
def _set(kind: str, name: str) -> CharSet:
    ranges = []
    end = 0
    text = _properties()[kind, name]
    for part in text.split(",") if text else ():
        gap, _, length = part.partition(".")
        low = end + int(gap, 36)
        high = low + (int(length, 36) if length else 0)
        ranges.append((low, high))
        end = high + 1
    return CharSet(ranges)


def category_alias(alias: str) -> str | None:
    """The short name of a General_Category value or alias, else None."""
    return _properties().get(("g", alias))


@cache
def category(short_name: str) -> CharSet:
    parts = _GROUPS.get(short_name, (short_name,))
    return CharSet().union(*(_set("G", part) for part in parts))


def script_alias(alias: str) -> str | None:
    """The long name of a Script value or alias, else None."""
    return _properties().get(("s", alias))


def script(name: str) -> CharSet:
    if ("S", name) not in _properties():
        return CharSet()  # listed in PropertyValueAliases.txt, but unused
    return _set("S", name)


def script_extensions(name: str) -> CharSet:
    if ("X", name) not in _properties():
        return CharSet()
    return _set("X", name)


@cache
def binary_property(name: str) -> CharSet:
    """A binary property by its canonical name."""
    if name == "Any":
        return CharSet([(0, 0x10FFFF)])
    if name == "ASCII":
        return CharSet([(0, 0x7F)])
    if name == "Assigned":
        return category("Cn").complement(0x10FFFF)
    return _set("B", name)


@cache
def _strings() -> dict[str, frozenset[tuple[int, ...]]]:
    table = {}
    for line in _read("strings.gz").splitlines():
        name, *strings = line.split(" ")
        table[name] = frozenset(
            tuple(int(code, 16) for code in item.split("-")) for item in strings
        )
    table["RGI_Emoji"] = frozenset().union(*table.values())
    return table


def string_property(name: str) -> frozenset[tuple[int, ...]]:
    """The strings of a property of strings, each a tuple of code points."""
    return _strings()[name]


@cache
def _case() -> dict[str, dict[int, int]]:
    tables = {}
    for line in _read("case.gz").splitlines():
        kind, *items = line.split(" ")
        table = {}
        for item in items:
            key, value = item.split(":")
            table[int(key, 36)] = int(value, 36)
        tables[kind] = table
    return tables


def case_folding() -> dict[int, int]:
    """Simple case folding: code point to code point, where they differ."""
    return _case()["F"]


def uppercase() -> dict[int, int]:
    """Canonicalize without ``u``: code unit to code unit, where they differ."""
    return _case()["U"]


def _classes(mapping: dict[int, int]) -> dict[int, tuple[int, ...]]:
    """Canonical value to every character that canonicalizes to it.

    Only the classes with a member other than the canonical value itself are
    listed; any other character is alone in its class.
    """
    classes: dict[int, list[int]] = {}
    for char, canonical in mapping.items():
        classes.setdefault(canonical, []).append(char)
    for canonical, members in classes.items():
        if mapping.get(canonical, canonical) == canonical:
            members.append(canonical)
    return {key: tuple(members) for key, members in classes.items()}


@cache
def case_folding_classes() -> dict[int, tuple[int, ...]]:
    return _classes(case_folding())


@cache
def uppercase_classes() -> dict[int, tuple[int, ...]]:
    return _classes(uppercase())
