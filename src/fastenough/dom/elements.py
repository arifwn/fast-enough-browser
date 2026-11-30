"""Element categories shared by the parser, the serializer and fragment parsing."""

# Elements that never have children or an end tag, see "void elements" in the HTML
# standard. The list includes obsolete elements that are treated the same way.
VOID_ELEMENTS = frozenset(
    {
        "area",
        "base",
        "basefont",
        "bgsound",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "keygen",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

# Elements whose text children are serialized literally, see the HTML fragment
# serialization algorithm. ``noscript`` is only in this list when scripting is
# enabled, so it is not included: ``dom`` has no scripting.
RAW_TEXT_ELEMENTS = frozenset(
    {"iframe", "noembed", "noframes", "plaintext", "script", "style", "xmp"}
)
