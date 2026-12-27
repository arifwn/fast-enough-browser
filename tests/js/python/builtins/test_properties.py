"""Names, lengths and attributes of the built-ins, against Node's."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.api.strings import from_code_units
from fastenough.js.python.runtime.symbols import Symbol

DATA = json.loads((Path(__file__).parent / "data/properties.json").read_text())
FAMILIES = [
    "Boolean",
    "Boolean.prototype",
    "Number",
    "Number.prototype",
    "BigInt",
    "BigInt.prototype",
    "Math",
    "String",
    "String.prototype",
    "Object",
    "Object.prototype",
    "Array",
    "Array.prototype",
    "JSON",
    "Date",
    "Date.prototype",
]


def _properties(obj):
    """Name to (flags, name, length, accessor) of an engine object."""
    found = {}
    for key, desc in obj.properties.items():
        if isinstance(key, Symbol):
            key = f"[{key.description}]"
        else:
            key = from_code_units(key)
        flags = "".join(
            letter
            for letter, on in (
                ("w", desc.writable),
                ("e", desc.enumerable),
                ("c", desc.configurable),
            )
            if on
        )
        row = {"flags": flags}
        value = desc.value if desc.get is None else desc.get
        if getattr(value, "call", None) is not None:
            row["name"] = from_code_units(value.properties["name"].value)
            row["length"] = int(value.properties["length"].value)
        if desc.get is not None:
            row["accessor"] = True
        found[key] = row
    return found


@pytest.mark.parametrize("family", FAMILIES)
def test_properties(s, family):
    found = _properties(s(family)._object)
    expected = DATA[family]
    assert sorted(found) == sorted(expected)
    assert {k: found[k] for k in expected} == expected
