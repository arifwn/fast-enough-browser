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

# Elements whose content is tokenized in a text mode, grouped by the tokenizer
# state the tree builder enters after inserting the element (see "Parsing HTML
# fragments" and the RCDATA/RAWTEXT/script data/PLAINTEXT states). ``noscript``
# only uses RAWTEXT when scripting is enabled, so it is not included: ``dom``
# has no scripting.
RCDATA_ELEMENTS = frozenset({"textarea", "title"})
RAWTEXT_ELEMENTS = frozenset({"iframe", "noembed", "noframes", "style", "xmp"})
SCRIPT_DATA_ELEMENTS = frozenset({"script"})
PLAINTEXT_ELEMENTS = frozenset({"plaintext"})

# Elements whose text children are serialized literally, see the HTML fragment
# serialization algorithm. RCDATA elements (title, textarea) are not included:
# their text is escaped normally.
RAW_TEXT_ELEMENTS = RAWTEXT_ELEMENTS | SCRIPT_DATA_ELEMENTS | PLAINTEXT_ELEMENTS
