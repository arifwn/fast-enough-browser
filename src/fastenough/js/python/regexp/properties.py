"""The names of ``\\p{...}`` (ECMA-262 tables 65 to 67) and their sets."""

from __future__ import annotations

from fastenough.js.python.regexp import unicode_data
from fastenough.js.python.regexp.charset import CharSet

__all__ = ["PropertyRef", "find_property", "property_set"]

# table-binary-unicode-properties: canonical name, then aliases.
_BINARY_NAMES = """\
ASCII;ASCII_Hex_Digit AHex;Alphabetic Alpha;Any;Assigned;Bidi_Control Bidi_C;
Bidi_Mirrored Bidi_M;Case_Ignorable CI;Cased;Changes_When_Casefolded CWCF;
Changes_When_Casemapped CWCM;Changes_When_Lowercased CWL;
Changes_When_NFKC_Casefolded CWKCF;Changes_When_Titlecased CWT;
Changes_When_Uppercased CWU;Dash;Default_Ignorable_Code_Point DI;Deprecated Dep;
Diacritic Dia;Emoji;Emoji_Component EComp;Emoji_Modifier EMod;
Emoji_Modifier_Base EBase;Emoji_Presentation EPres;Extended_Pictographic ExtPict;
Extender Ext;Grapheme_Base Gr_Base;Grapheme_Extend Gr_Ext;Hex_Digit Hex;
IDS_Binary_Operator IDSB;IDS_Trinary_Operator IDST;ID_Continue IDC;ID_Start IDS;
Ideographic Ideo;Join_Control Join_C;Logical_Order_Exception LOE;Lowercase Lower;
Math;Noncharacter_Code_Point NChar;Pattern_Syntax Pat_Syn;
Pattern_White_Space Pat_WS;Quotation_Mark QMark;Radical;Regional_Indicator RI;
Sentence_Terminal STerm;Soft_Dotted SD;Terminal_Punctuation Term;
Unified_Ideograph UIdeo;Uppercase Upper;Variation_Selector VS;White_Space space;
XID_Continue XIDC;XID_Start XIDS"""

_BINARY = {
    name: group.split()[0]
    for group in _BINARY_NAMES.replace("\n", "").split(";")
    for name in group.split()
}

# table-nonbinary-unicode-properties.
_NONBINARY = {
    "General_Category": "gc",
    "gc": "gc",
    "Script": "sc",
    "sc": "sc",
    "Script_Extensions": "scx",
    "scx": "scx",
}

# A property: ("gc", short name), ("sc", long name), ("scx", long name),
# ("binary", canonical name) or ("strings", name).
PropertyRef = tuple[str, str]


def find_property(name: str, value: str | None) -> PropertyRef | None:
    """Resolve ``\\p{name=value}``, or ``\\p{name}`` when ``value`` is None.

    Return None when the names are not ones ECMA-262 allows.
    """
    if value is None:
        category = unicode_data.category_alias(name)
        if category is not None:
            return "gc", category
        if name in _BINARY:
            return "binary", _BINARY[name]
        if name in unicode_data.STRING_PROPERTIES:
            return "strings", name
        return None
    kind = _NONBINARY.get(name)
    if kind is None:
        return None
    if kind == "gc":
        found = unicode_data.category_alias(value)
    else:
        found = unicode_data.script_alias(value)
    return None if found is None else (kind, found)


def property_set(ref: PropertyRef) -> CharSet:
    """The code points of a property that is not a property of strings."""
    kind, name = ref
    if kind == "gc":
        return unicode_data.category(name)
    if kind == "sc":
        return unicode_data.script(name)
    if kind == "scx":
        return unicode_data.script_extensions(name)
    return unicode_data.binary_property(name)
