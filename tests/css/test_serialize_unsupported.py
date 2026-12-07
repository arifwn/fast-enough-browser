"""Keeping the declarations the engine cannot validate (roadmap step 9a).

``serialize_declaration_list`` with ``include_unsupported=True`` writes a
declaration list's source order back, so real-world CSS keeps its text; the
default stays CSSOM's behavior (browsers' ``cssText`` drops what they do
not support). A hand table pins the ordering and folding rule, the name
casing, nested rules and inlined imports; randomized sheets check that the
output reparse has the same declarations and that the cascade, which never
reads raw declarations, is unchanged by the flag.
"""

import random

import pytest

from fastenough import css
from fastenough.css import parser as css_parser
from fastenough.css import serialize
from fastenough.css.stylesheet import Origin

# -- The hand table ---------------------------------------------------------------


def _declarations(style):
    """The ``Declaration`` objects a parsed ``style`` attribute holds."""
    return [
        item
        for item in css_parser.parse_declaration_list(style)
        if isinstance(item, css_parser.Declaration)
    ]


LIST_CASES = [
    # With the flag the source order comes back, unvalidated parts included.
    (
        "display: flex; transform: rotate(1deg); color: red",
        "display: flex; transform: rotate(1deg); color: rgb(255, 0, 0);",
    ),
    # Unknown names are written lowercased, whatever the source case.
    (
        "TRANSFORM: Rotate(1Deg); -WEBKIT-Box-Shadow: 1px 2px",
        "transform: Rotate(1Deg); -webkit-box-shadow: 1px 2px;",
    ),
    # Custom properties keep their case, valid or not; a malformed var()
    # makes even a custom property invalid at parse time.
    (
        "--My-Var: 1px; --Broken: var(--x --y); color: red",
        "--My-Var: 1px; --Broken: var(--x --y); color: rgb(255, 0, 0);",
    ),
    # An invalid value of a known property is kept as written.
    ("color: oklch(50% 0.1 200)", "color: oklch(50% 0.1 200);"),
    ("margin: 1px 2px 3px 4px 5px", "margin: 1px 2px 3px 4px 5px;"),
    # !important survives on kept declarations.
    (
        "transform: rotate(1deg) !important; color: red",
        "transform: rotate(1deg) !important; color: rgb(255, 0, 0);",
    ),
    # Duplicates keep their positions.
    (
        "color: red; transform: x; color: blue",
        "color: rgb(255, 0, 0); transform: x; color: rgb(0, 0, 255);",
    ),
    # A run of validated declarations folds into shorthands, but a
    # declaration is never moved across an unsupported one.
    (
        "margin-top: 1px; margin-right: 2px; margin-bottom: 3px; margin-left: 4px; transform: x; margin: 0",
        "margin: 1px 2px 3px 4px; transform: x; margin: 0px;",
    ),
    # var() is kept whatever it wraps, well-formed or not.
    (
        "color: var(--missing, blue); width: var(--broken)",
        "color: var(--missing, blue); width: var(--broken);",
    ),
    # The value text is trimmed only at the ends; inner spacing is exact.
    ("transform:    rotate( 1deg )   ", "transform: rotate( 1deg );"),
    # An empty value is still a declaration; junk that never became one
    # (no colon) is dropped, as in the stylesheet parse.
    ("bogus: ; !junk; color: red", "bogus: ; color: rgb(255, 0, 0);"),
    # Nothing to write is the empty string, in both modes.
    ("transform: x", "transform: x;"),
]


@pytest.mark.parametrize(("style", "expected"), LIST_CASES)
def test_serialize_declaration_list_keeps_the_source_order(style, expected):
    assert (
        serialize.serialize_declaration_list(
            _declarations(style), include_unsupported=True
        )
        == expected
    )


DEFAULT_CASES = [
    # The default is CSSOM's behavior: everything unvalidated drops.
    (
        "display: flex; transform: rotate(1deg); color: red",
        "display: flex; color: rgb(255, 0, 0);",
    ),
    ("transform: x", ""),
    (
        "--My-Var: 1px; --Broken: var(--x --y); color: red",
        "--My-Var: 1px; color: rgb(255, 0, 0);",
    ),
    (
        "margin-top: 1px; margin-right: 2px; margin-bottom: 3px; margin-left: 4px; transform: x; margin: 0",
        "margin: 0px;",
    ),
]


@pytest.mark.parametrize(("style", "expected"), DEFAULT_CASES)
def test_serialize_declaration_list_default_drops_the_rest(style, expected):
    """The default equals ``serialize_declaration_block`` over the validated
    longhands: every existing output stays as it was."""
    assert serialize.serialize_declaration_list(_declarations(style)) == expected


# -- Rules, nested rules and inlined imports ---------------------------------------


def test_serialize_rule_writes_the_kept_declarations():
    rule = css.parse_stylesheet("a { color: red; transform: x; margin: 0 }").rules[0]

    assert serialize.serialize_rule(rule) == "a { color: rgb(255, 0, 0); margin: 0px; }"
    assert (
        serialize.serialize_rule(rule, include_unsupported=True)
        == "a { color: rgb(255, 0, 0); transform: x; margin: 0px; }"
    )


def test_nested_declarations_rules_keep_their_unsupported_declarations():
    sheet = css.parse_stylesheet(
        "a { color: red; transform: x; & b { color: blue; zoom: 2 } }"
    )
    rule = sheet.rules[0]
    nested = rule.rules[0]

    assert serialize.serialize_rule(nested) == "& b { color: rgb(0, 0, 255); }"
    assert (
        serialize.serialize_rule(nested, include_unsupported=True)
        == "& b { color: rgb(0, 0, 255); zoom: 2; }"
    )
    # A trailing declarations run with only unvalidated declarations is
    # invisible by default and written with the flag.
    sheet = css.parse_stylesheet("a { color: red; & b { color: blue } zoom: 2 }")
    assert serialize.serialize_rule(sheet.rules[0]) == (
        "a {\n  color: rgb(255, 0, 0);\n  & b { color: rgb(0, 0, 255); }\n}"
    )
    assert serialize.serialize_rule(sheet.rules[0], include_unsupported=True) == (
        "a {\n  color: rgb(255, 0, 0);\n  & b { color: rgb(0, 0, 255); }\n  zoom: 2;\n}"
    )


def test_media_inside_a_style_rule_honors_the_flag():
    sheet = css.parse_stylesheet(
        "a { color: red; transform: x; @media print { b { zoom: 1 } } }"
    )

    assert serialize.serialize_stylesheet(sheet) == (
        "a {\n  color: rgb(255, 0, 0);\n  @media print {\n  & b { }\n}\n}"
    )
    assert serialize.serialize_stylesheet(sheet, include_unsupported=True) == (
        "a {\n"
        "  color: rgb(255, 0, 0); transform: x;\n"
        "  @media print {\n"
        "  & b { zoom: 1; }\n"
        "}\n}"
    )


def test_an_inlined_import_rebases_the_url_in_a_kept_declaration():
    def loader(url):
        return "p { transform: translate(x.png); margin: 0 }"

    sheet = css.parse_stylesheet(
        "@import url(s/a.css);", base_url="https://ex.test/main.css", loader=loader
    )

    text = serialize.serialize_stylesheet(
        sheet, include_imports=True, include_unsupported=True
    )
    assert text == "p { transform: translate(x.png); margin: 0px; }"
    reparsed = css.parse_stylesheet(text, base_url="https://ex.test/main.css")
    assert serialize.serialize_rule(reparsed.rules[0], include_unsupported=True) == text


def test_an_inlined_import_honors_the_flag_by_default_too():
    def loader(url):
        return "p { transform: translate(x.png); margin: 0 }"

    sheet = css.parse_stylesheet(
        "@import url(s/a.css);", base_url="https://ex.test/main.css", loader=loader
    )

    text = serialize.serialize_stylesheet(sheet, include_imports=True)
    assert text == "p { margin: 0px; }"


# -- Randomized round trips --------------------------------------------------------

# Validated declarations, declarations that stay unvalidated whatever this
# engine adds later, and shapes around them.
_POOL = (
    "color: red",
    "color: green !important",
    "margin: 0",
    "margin: 1px 2px",
    "margin-top: 3px",
    "border: 1px solid red",
    "--x: 1",
    "--y: var(--x)",
    "color: var(--x, blue)",
    "content: open-quote",
    "transform: rotate(1deg)",
    "transition: all .2s",
    "grid-template-columns: 1fr 1fr",
    "-webkit-box-shadow: 1px 2px",
    "zoom: 2",
    "color: oklch(50% 0.1 200)",
    "display: flexy",
    "margin: 1px 2px 3px 4px 5px",
    "width: 1",
    "TRANSFORM: Rotate(1Deg)",
    "--Case-Kept: 2px",
)


def _declaration_list(rng):
    count = rng.randint(1, 6)
    return "; ".join(rng.choice(_POOL) for _ in range(count))


def _normalize_ws(text):
    return " ".join(text.split())


def _declaration_view(declarations):
    """Names, whitespace-normalized value text and importance, in order."""
    return [
        (
            declaration.name,
            _normalize_ws(css_parser.source_text(declaration.value)),
            declaration.important,
        )
        for declaration in declarations
    ]


def _unsupported(declarations):
    """The declarations the engine cannot validate, in source order."""
    return [
        declaration
        for declaration in declarations
        if css.properties.declaration_status(declaration.name, declaration.value)
        is not None
    ]


@pytest.mark.parametrize("seed", range(200))
def test_a_kept_declaration_list_reparses_to_itself(seed):
    rng = random.Random(seed)
    style = _declaration_list(rng)
    sheet = css.parse_stylesheet(f"a {{ {style} }}")
    rule = sheet.rules[0]
    text = serialize.serialize_declaration_list(
        rule.declarations, include_unsupported=True
    )

    reparsed = css.parse_stylesheet(f"a {{ {text} }}")
    # The declarations this engine cannot validate come back with the same
    # names, importance and value text, in the same order. The validated
    # ones may fold into shorthands or rewrite their values; their meaning
    # is covered by the cascade test below.
    assert _declaration_view(_unsupported(reparsed.rules[0].declarations)) == (
        _declaration_view(_unsupported(rule.declarations))
    )
    # A fixed point: serializing what was read back writes the same text.
    again = serialize.serialize_declaration_list(
        reparsed.rules[0].declarations, include_unsupported=True
    )
    assert again == text


@pytest.mark.parametrize("seed", range(50))
def test_the_flag_does_not_change_the_cascade(seed):
    """A sheet written with the flag and one without it cascade identically,
    because the cascade reads only validated longhands."""
    rng = random.Random(seed)
    source = "\n".join(
        f"a, b {{ {rng.choice(_POOL)} }} p {{ {rng.choice(_POOL)} }}"
        for _ in range(rng.randint(1, 4))
    )
    kept = css.parse_stylesheet(
        serialize.serialize_stylesheet(
            css.parse_stylesheet(source), include_unsupported=True
        )
    )
    dropped = css.parse_stylesheet(
        serialize.serialize_stylesheet(css.parse_stylesheet(source))
    )

    class Element:
        local_name = "p"
        parent_element = None
        previous_element_sibling = None
        next_element_sibling = None

        def get_attribute(self, name):
            return None

        def element_children(self):
            return iter(())

    element = Element()
    one = css.StyleResolver(author=kept, user_agent=())
    two = css.StyleResolver(author=dropped, user_agent=())

    def view(resolver):
        return {
            name: (
                str(serialize.serialize_specified(name, declaration.value)),
                declaration.important,
            )
            for name, declaration in resolver.cascaded_values(element).items()
        }

    assert view(one) == view(two)


def test_the_user_agent_sheet_keeps_its_unsupported_declarations():
    sheet = css.default_stylesheet()
    kept = serialize.serialize_stylesheet(sheet, include_unsupported=True)
    reparsed = css.parse_stylesheet(kept, origin=Origin.USER_AGENT)
    assert reparsed.dropped_rules == 0
    again = serialize.serialize_stylesheet(reparsed, include_unsupported=True)
    assert again == kept
