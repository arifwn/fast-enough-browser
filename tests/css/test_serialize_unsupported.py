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
    ("color: color(--foo 1 0 0)", "color: color(--foo 1 0 0);"),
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
    "color: color(--foo 1 0 0)",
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


# -- Text that must not leak into what follows (9a review) ------------------------


def _sheet_text(text, include_unsupported=True):
    return serialize.serialize_stylesheet(
        css.parse_stylesheet(text), include_unsupported=include_unsupported
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Names are identifiers: an escaped colon or a leading digit stays
        # escaped, or the name would read back as another declaration.
        ("a{f\\:oo: x} b{c:d}", "a { f\\:oo: x; }\nb { c: d; }"),
        ("a{\\31 x: y} b{c:d}", "a { \\31 x: y; }\nb { c: d; }"),
        ("a{--a\\:b: x} b{c:d}", "a { --a\\:b: x; }\nb { c: d; }"),
        ("@m\\:x a; b{c:d}", "@m\\:x a;\nb { c: d; }"),
        # A construct the input ended inside is closed.
        ('a{foo: "abc', 'a { foo: "abc"; }'),
        ("a{foo: f(x", "a { foo: f(x); }"),
        ("a{foo: [x", "a { foo: [x]; }"),
        ("a{foo: url(x", 'a { foo: url("x"); }'),
        ("a{foo: x\\", "a { foo: x�; }"),
        ('a{--x: "abc', 'a { --x: "abc"; }'),
        ("a{--x: f(x", "a { --x: f(x); }"),
        ('@foo "abc', '@foo "abc";'),
        # A bad string and a lone backslash keep the newline that ended them.
        ('a{foo: "abc\n; bar: x}', 'a { foo: "abc\n; bar: x; }'),
        ("a{foo: x \\\n}", "a { foo: x \\\n; }"),
        # Trimming is by token: an escaped space and a non-ASCII space are
        # part of the identifier.
        ("a{foo: a\\ }", "a { foo: a\\ ; }"),
        ("a{foo: a　}", "a { foo: a　; }"),
        # A comment between two tokens that would merge is kept as /**/.
        ("a{--x: a/**/b}", "a { --x: a/**/b; }"),
        ("a{foo: a/**/1}", "a { foo: a/**/1; }"),
    ],
)
def test_kept_text_reparses_to_itself(source, expected):
    out = _sheet_text(source)
    assert out == expected
    assert _sheet_text(out) == out


def test_custom_property_comments_survive_the_default_mode_too():
    assert _sheet_text("a{--x: a/**/b}", False) == "a { --x: a/**/b; }"


@pytest.mark.parametrize("include_unsupported", [False, True])
def test_invalid_rules_write_nothing(include_unsupported):
    # The stylesheet keeps a ParseError marker for a stray "}" or a rule the
    # input ended inside; serializing the sheet skips it instead of raising.
    assert _sheet_text("a{} b{--c:d} }", include_unsupported) == "a { }\nb { --c: d; }"
    assert _sheet_text("a{} f(} b{c:d}", include_unsupported) == "a { }"


_FUZZ_POOL = [
    "a", "a\\ ", "1px", "red", "url(x)", "url(y", "'s'", '"s', "f(", "(", "[",
    ")", "]", ",", "/", "!important", "#x", "-x", "--y", "\\:", "\\31 ",
    "\\\\", "\\", "@k", ":", "%", "+", ".5e3", "u+12", "<!--", "-->", " ",
    "margin", "0", "auto", "var(--q)", "calc(1px+2px)", "{", "}",
]  # fmt: skip
_FUZZ_NAMES = [
    "foo", "-webkit-x", "margin", "color", "opacity", "flex", "--c",
    "outline", "font", "gap", "FOO", "x\\:y", "\\31 x",
]  # fmt: skip


@pytest.mark.parametrize(
    "text",
    [
        "a{background-image: linear-gradient(red, blue",
        "a{background: conic-gradient(from 1turn, red, blue",
        "a{width: calc(1px + 2px",
        "a{width: min(1px, calc(2px",
        "a{background-image: url('x'",
    ],
)
@pytest.mark.parametrize("include_unsupported", [False, True])
def test_input_cut_off_at_the_end_settles_after_one_pass(text, include_unsupported):
    # The serializer writes a function the input ended inside closed, so
    # the parser must accept it unclosed too (9b review).
    first = serialize.serialize_stylesheet(
        css.parse_stylesheet(text), include_unsupported=include_unsupported
    )
    second = serialize.serialize_stylesheet(
        css.parse_stylesheet(first), include_unsupported=include_unsupported
    )
    assert first == second
    assert first != "a { }"


@pytest.mark.parametrize("seed", range(300))
def test_random_junk_settles_after_one_pass(seed):
    # Reparsing can normalize once (a dropped nested rule merges the blocks
    # around it, a closed string becomes valid), but the text it writes is
    # then a fixed point: nothing it wrote swallowed what followed.
    rng = random.Random(seed)
    body = ";".join(
        rng.choice(_FUZZ_NAMES)
        + ":"
        + "".join(rng.choice(_FUZZ_POOL) for _ in range(rng.randint(0, 5)))
        for _ in range(rng.randint(1, 5))
    )
    once = _sheet_text(_sheet_text("a{" + body + "} b{c:d}"))
    assert _sheet_text(once) == once


def test_a_gradient_with_an_unsupported_stop_is_kept_but_dropped_by_default():
    # A custom-profile color() stop is valid CSS this engine cannot parse, so
    # the whole gradient is an invalid value: the serializer's default mode
    # drops it (as a browser's cssText does) and include_unsupported keeps the
    # text. An oklch() stop parses now (step 9c).
    declarations = _declarations(
        "background-image: linear-gradient(red, color(--foo 1 0 0))"
    )
    assert serialize.serialize_declaration_list(declarations) == ""
    assert (
        serialize.serialize_declaration_list(declarations, include_unsupported=True)
        == "background-image: linear-gradient(red, color(--foo 1 0 0));"
    )
