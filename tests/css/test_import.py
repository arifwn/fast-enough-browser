"""``@import``: syntax, loading, positions, layers and the cascade."""

import codecs
import gc
import random
import time

import pytest

from fastenough import css
from fastenough.css import media, parser, values
from fastenough.css.stylesheet import (
    IMPORT_REPEAT_ALLOWANCE,
    MAX_IMPORTS,
    MAX_LAYER_DEPTH,
    AnonymousLayer,
    ImportRule,
    MediaRule,
    Origin,
    StyleRule,
    StyleSheet,
)

GREEN = "rgb(0, 128, 0)"
RED = "rgb(255, 0, 0)"
BLUE = "rgb(0, 0, 255)"


class FakeElement:
    """Smallest object implementing the element protocol, plus attributes."""

    def __init__(self, local_name, attributes=None, *children):
        self.local_name = local_name
        self.attributes = dict(attributes or {})
        self.parent_element = None
        self._children = list(children)
        for child in children:
            child.parent_element = self

    def get_attribute(self, name):
        return self.attributes.get(name)

    def element_children(self):
        return iter(self._children)

    def _sibling(self, step):
        if self.parent_element is None:
            return None
        siblings = self.parent_element._children
        index = next(i for i, node in enumerate(siblings) if node is self) + step
        return siblings[index] if 0 <= index < len(siblings) else None

    @property
    def previous_element_sibling(self):
        return self._sibling(-1)

    @property
    def next_element_sibling(self):
        return self._sibling(1)


def E(name, attributes=None, *children):
    return FakeElement(name, attributes, *children)


def _child(name="div", attributes=None):
    parent = E("section", None, E(name, attributes))
    return parent._children[0]


class Loader:
    """A dict-backed loader that records the URLs it was asked for."""

    def __init__(self, files=None):
        self.files = dict(files or {})
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        result = self.files.get(url)
        if isinstance(result, Exception):
            raise result
        return result


def sheet(text, origin=Origin.AUTHOR, **kwargs):
    return css.parse_stylesheet(text, origin=origin, **kwargs)


def resolver(**stylesheets):
    return css.StyleResolver(**stylesheets)


def color(element, **stylesheets):
    style = resolver(**stylesheets).computed_style(element)
    return values.serialize_color(style["color"])


def _padded(source, length):
    """Pad a stylesheet with whitespace to an exact character length."""
    assert len(source) <= length
    return source + " " * (length - len(source))


def _loaded_import_urls(root):
    """Every loaded import URL in a sheet tree, depth-first."""
    urls = []
    stack = [root]
    while stack:
        current = stack.pop()
        for rule in current.rules:
            if isinstance(rule, ImportRule) and rule.stylesheet is not None:
                urls.append(rule.url)
                stack.append(rule.stylesheet)
    return urls


# Syntax.


@pytest.mark.parametrize("prelude", ["url(a.css)", 'url("a.css")', '"a.css"'])
def test_the_three_url_forms(prelude):
    loader = Loader()
    parsed = sheet(f"@import {prelude};", loader=loader)

    (rule,) = parsed.rules
    assert isinstance(rule, ImportRule)
    assert rule.href == "a.css"
    assert rule.url == "a.css"
    assert rule.layer is None
    assert rule.supports is None
    assert rule.supports_text == ""
    assert rule.media.matches(media.MediaContext())
    assert rule.media_text == ""
    assert rule.stylesheet is None
    assert rule.load_error is None
    assert rule.index == 0
    assert rule.source_order == 0
    assert rule.parent_rule is None
    assert rule.raw.name.lower() == "import"


@pytest.mark.parametrize(
    ("prelude", "expected"),
    [
        ("layer", None),
        ("LAYER", None),
        ("layer(a)", ("a",)),
        ("layer(a.b)", ("a", "b")),
        ("layer( a.b )", ("a", "b")),
    ],
)
def test_layer_syntax(prelude, expected):
    (rule,) = sheet(f'@import "a.css" {prelude};').rules

    if expected is None:
        assert isinstance(rule.layer, tuple)
        assert len(rule.layer) == 1
        assert isinstance(rule.layer[0], AnonymousLayer)
    else:
        assert rule.layer == expected


@pytest.mark.parametrize(
    ("prelude", "text", "matches"),
    [
        ("supports((display: block))", "(display: block)", True),
        ("supports(display: block)", "display: block", True),
        ("supports((unknown: x))", "(unknown: x)", False),
    ],
)
def test_supports_syntax(prelude, text, matches):
    (rule,) = sheet(f'@import "a.css" {prelude};').rules

    assert rule.supports is not None
    assert rule.supports.matches is matches
    assert rule.supports_text == text


@pytest.mark.parametrize("prelude", ["supports(bogus)", "supports()"])
def test_an_unknown_supports_condition_is_valid_but_false(prelude):
    (rule,) = sheet(f'@import "a.css" {prelude};').rules

    assert rule.supports is not None
    assert not rule.supports.matches


def test_a_media_list_is_kept():
    (rule,) = sheet('@import "a.css" print and (min-width: 10px);').rules

    assert rule.media_text == "print and (min-width: 10px)"
    assert not rule.media.matches(media.MediaContext())
    assert rule.media.matches(media.MediaContext(media_type="print", width=20))


def test_the_grammar_order_reads_a_late_layer_as_media():
    (rule,) = sheet('@import "a.css" supports(display: block) layer;').rules

    assert rule.supports_text == "display: block"
    assert rule.layer is None
    assert rule.media_text == "layer"
    assert not rule.media.matches(media.MediaContext())


@pytest.mark.parametrize(
    "source",
    [
        "@import;",
        "@import url(a.css b.css);",
        "@import foo.css;",
        '@import "a.css" layer();',
        '@import "a.css" layer(a, b);',
        '@import "a.css" layer(revert);',
        '@import "a.css" layer(a .b);',
        '@import "a.css" {}',
        '@media print { @import "a.css"; }',
        '@supports (display: block) { @import "a.css"; }',
        '@layer x { @import "a.css"; }',
    ],
)
def test_invalid_import_forms_are_dropped(source):
    parsed = sheet(source)

    assert parsed.dropped_rules == 1
    assert not any(isinstance(rule, ImportRule) for rule in parsed.rules)


def test_an_import_layer_past_the_depth_limit_is_invalid():
    name = ".".join(["a"] * (MAX_LAYER_DEPTH + 1))
    parsed = sheet(f'@import "a.css" layer({name});')

    assert parsed.dropped_rules == 1
    assert parsed.rules == []


def test_the_fields_of_an_import_rule():
    loader = Loader({"https://example.com/css/a.css": "p { color: red }"})
    parsed = sheet(
        '@import "a.css" layer(x.y) supports((display: block)) print;',
        base_url="https://example.com/css/main.css",
        loader=loader,
    )

    (rule,) = parsed.rules
    assert rule.href == "a.css"
    assert rule.url == "https://example.com/css/a.css"
    assert rule.layer == ("x", "y")
    assert rule.supports_text == "(display: block)"
    assert rule.supports.matches
    assert rule.media_text == "print"
    assert rule.stylesheet is not None
    assert rule.load_error is None
    assert rule.index == 0
    assert rule.source_order == 0
    assert rule.parent_rule is None
    assert isinstance(rule.raw, parser.AtRule)
    assert rule.stylesheet.owner_rule is rule
    assert rule.stylesheet.url == "https://example.com/css/a.css"


# Position.


def test_charset_and_layer_statements_before_imports_keep_them_valid():
    loader = Loader()
    parsed = sheet(
        '@charset "utf-8"; @layer a; @import "x.css"; @import "y.css";',
        loader=loader,
    )

    assert parsed.dropped_rules == 0
    imports = [rule for rule in parsed.rules if isinstance(rule, ImportRule)]
    assert [rule.href for rule in imports] == ["x.css", "y.css"]


def test_a_layer_statement_between_imports_ends_the_section():
    parsed = sheet('@import "x.css"; @layer theme; @import "y.css";')

    assert parsed.dropped_rules == 1
    imports = [rule for rule in parsed.rules if isinstance(rule, ImportRule)]
    assert [rule.href for rule in imports] == ["x.css"]


@pytest.mark.parametrize(
    "before",
    [
        "p { color: red }",
        "@media print { p { color: red } }",
        "@supports (display: block) { p { color: red } }",
        "@font-face { font-family: test }",
        "@layer x { p { color: red } }",
    ],
)
def test_a_kept_rule_before_an_import_ends_the_section(before):
    parsed = sheet(f'{before} @import "x.css";')

    assert parsed.dropped_rules == 1
    assert not any(isinstance(rule, ImportRule) for rule in parsed.rules)


def test_a_dropped_rule_before_an_import_keeps_it_valid():
    parsed = sheet('p:unknown-thing { color: red } @import "x.css"; p { color: blue }')

    assert parsed.dropped_rules == 1
    imports = [rule for rule in parsed.rules if isinstance(rule, ImportRule)]
    assert [rule.href for rule in imports] == ["x.css"]


def test_an_import_after_another_import_is_valid():
    parsed = sheet('@import "x.css"; @import "y.css";')

    assert parsed.dropped_rules == 0
    assert len(parsed.rules) == 2


@pytest.mark.parametrize(
    "before",
    ["@foo;", "@foo { }", "@supports-condition --x { (color: red) }"],
)
def test_an_unknown_raw_at_rule_before_an_import_keeps_it_valid(before):
    parsed = sheet(f'{before} @import "x.css";')

    assert parsed.dropped_rules == 0
    (import_rule,) = [rule for rule in parsed.rules if isinstance(rule, ImportRule)]
    assert import_rule.href == "x.css"


@pytest.mark.parametrize("before", ["@namespace svg url(x);", "@keyframes k { }"])
def test_a_known_raw_at_rule_before_an_import_ends_the_section(before):
    parsed = sheet(f'{before} @import "x.css";')

    assert parsed.dropped_rules == 1
    assert not any(isinstance(rule, ImportRule) for rule in parsed.rules)


# Loading.


def test_a_string_result_is_used_as_is():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet('@import "a.css";', loader=loader)

    (rule,) = parsed.rules
    assert loader.calls == ["a.css"]
    assert rule.stylesheet is not None
    (style_rule,) = rule.stylesheet.rules
    assert isinstance(style_rule, StyleRule)


@pytest.mark.parametrize(
    ("source", "codec"),
    [
        (b"p { color: red }", "utf-8"),
        (codecs.BOM_UTF8 + b"p { color: red }", "utf-8"),
        (codecs.BOM_UTF16_LE + "p { color: red }".encode("utf-16-le"), "utf-16-le"),
        (codecs.BOM_UTF16_BE + "p { color: red }".encode("utf-16-be"), "utf-16-be"),
    ],
)
def test_bytes_results_are_decoded(source, codec):
    loader = Loader({"a.css": source})
    parsed = sheet('@import "a.css";', loader=loader)

    (rule,) = parsed.rules
    (style_rule,) = rule.stylesheet.rules
    assert style_rule.selector_text == "p"
    assert values.serialize_color(style_rule.longhands[0].value) == RED


def test_invalid_utf8_bytes_are_replaced_not_rejected():
    loader = Loader({"a.css": b"p { content: \xff }"})
    parsed = sheet('@import "a.css";', loader=loader)

    (rule,) = parsed.rules
    assert rule.stylesheet is not None
    assert len(list(rule.stylesheet.style_rules())) == 1


def test_bytes_are_decoded_once_per_url(monkeypatch):
    from fastenough.css import stylesheet as stylesheet_module

    calls = []
    original = stylesheet_module._decode_stylesheet_bytes

    def counting_decode(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(stylesheet_module, "_decode_stylesheet_bytes", counting_decode)
    loader = Loader({"a.css": b"p { color: red }"})
    parsed = sheet('@import "a.css"; ' * 5, loader=loader)

    assert loader.calls == ["a.css"]
    assert len(calls) == 1
    imports = [rule for rule in parsed.rules if isinstance(rule, ImportRule)]
    assert len(imports) == 5
    assert all(rule.stylesheet is not None for rule in imports)


_UTF16_SHEET = 'p::after { content: "é" }'.encode("utf-16-le")


@pytest.mark.parametrize(
    "result",
    [
        'p::after { content: "é" }',
        'p::after { content: "é" }'.encode(),
        (_UTF16_SHEET, "utf-16le"),
        css.Resource('p::after { content: "é" }', "text/css; charset=utf-16le"),
        css.Resource('p::after { content: "é" }'.encode()),
        css.Resource('p::after { content: "é" }'.encode(), "text/css"),
        css.Resource(_UTF16_SHEET, "text/css; charset=utf-16le"),
        css.Resource(_UTF16_SHEET, 'text/plain; charset="UTF-16LE"'),
    ],
)
def test_every_loader_result_form_loads_an_import(result):
    parsed = sheet('@import "a.css";', loader=Loader({"a.css": result}))

    (rule,) = parsed.rules
    assert rule.load_error is None
    (style_rule,) = rule.stylesheet.rules
    assert style_rule.longhands[0].value == ("é",)


def test_a_resource_charset_is_used_for_a_link_and_its_import():
    files = {
        "https://ex/main.css": css.Resource(
            '@import "sub.css";'.encode("utf-16-le"), "text/css;charset=utf-16le"
        ),
        "https://ex/sub.css": css.Resource(
            'p::after { content: "é" }'.encode("cp1252"),
            "text/css; charset=windows-1252",
        ),
    }
    link = E("link", {"rel": "stylesheet", "href": "main.css"})
    document = E("html", None, E("head", None, link))

    (linked,) = css.document_stylesheets(document, url="https://ex/", loader=files.get)

    (rule,) = linked.rules
    (style_rule,) = rule.stylesheet.rules
    assert style_rule.longhands[0].value == ("é",)


def test_a_none_result_keeps_the_rule_without_a_sheet():
    loader = Loader({"a.css": None})
    parsed = sheet('@import "a.css";', loader=loader)

    (rule,) = parsed.rules
    assert loader.calls == ["a.css"]
    assert rule.stylesheet is None
    assert rule.load_error is None


def test_a_raising_loader_is_recorded_and_parsing_continues():
    error = ValueError("boom")
    loader = Loader({"a.css": error})
    parsed = sheet('@import "a.css"; p { color: blue }', loader=loader)

    import_rule, style_rule = parsed.rules
    assert import_rule.load_error is error
    assert import_rule.stylesheet is None
    assert isinstance(style_rule, StyleRule)


def test_without_a_loader_nothing_is_fetched():
    parsed = sheet('@import "a.css";')

    (rule,) = parsed.rules
    assert rule.stylesheet is None
    assert rule.load_error is None


def test_a_false_supports_condition_never_calls_the_loader():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet(
        '@import "a.css" supports((unknown: x));',
        loader=loader,
    )

    (rule,) = parsed.rules
    assert not rule.supports.matches
    assert loader.calls == []
    assert rule.stylesheet is None


def test_url_resolution_with_a_base_url():
    loader = Loader()
    parsed = sheet(
        '@import "sub/a.css"; @import "/root.css";',
        base_url="https://example.com/css/main.css",
        loader=loader,
    )

    assert [rule.url for rule in parsed.rules] == [
        "https://example.com/css/sub/a.css",
        "https://example.com/root.css",
    ]
    assert loader.calls == [
        "https://example.com/css/sub/a.css",
        "https://example.com/root.css",
    ]


def test_urls_are_used_as_written_without_a_base_url():
    loader = Loader()
    parsed = sheet('@import "sub/a.css";', loader=loader)

    (rule,) = parsed.rules
    assert rule.url == "sub/a.css"
    assert loader.calls == ["sub/a.css"]
    assert parsed.url is None


def test_nested_relative_urls_resolve_against_the_imported_sheet():
    loader = Loader(
        {
            "https://example.com/a/b/b.css": '@import "c.css";',
            "https://example.com/a/b/c.css": "p { color: red }",
        }
    )
    parsed = sheet(
        '@import "b/b.css";',
        base_url="https://example.com/a/main.css",
        loader=loader,
    )

    assert loader.calls == [
        "https://example.com/a/b/b.css",
        "https://example.com/a/b/c.css",
    ]
    (outer,) = parsed.rules
    assert outer.stylesheet.url == "https://example.com/a/b/b.css"
    (inner,) = outer.stylesheet.rules
    assert inner.stylesheet.url == "https://example.com/a/b/c.css"
    assert inner.stylesheet.owner_rule is inner


def test_each_url_is_loaded_once_but_parsed_per_occurrence():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet('@import "a.css"; @import "a.css";', loader=loader)

    first, second = parsed.rules
    assert loader.calls == ["a.css"]
    assert first.stylesheet is not None
    assert second.stylesheet is not None
    assert first.stylesheet is not second.stylesheet
    assert first.stylesheet.rules[0] is not second.stylesheet.rules[0]


def test_imports_are_loaded_in_depth_first_document_order():
    loader = Loader(
        {
            "a.css": '@import "c.css"; p { color: green }',
            "c.css": "p { color: blue }",
            "b.css": "p { color: red }",
        }
    )
    sheet('@import "a.css"; @import "b.css";', loader=loader)

    assert loader.calls == ["a.css", "c.css", "b.css"]


def test_a_self_import_is_a_cycle_and_is_not_loaded():
    loader = Loader()
    parsed = sheet('@import "a.css";', base_url="a.css", loader=loader)

    (rule,) = parsed.rules
    assert loader.calls == []
    assert rule.stylesheet is None


def test_an_a_b_a_cycle_is_not_loaded():
    loader = Loader(
        {
            "b.css": '@import "a.css"; p { color: green }',
        }
    )
    parsed = sheet('@import "b.css";', base_url="a.css", loader=loader)

    assert loader.calls == ["b.css"]
    (outer,) = parsed.rules
    (cycle,) = [rule for rule in outer.stylesheet.rules if isinstance(rule, ImportRule)]
    assert cycle.stylesheet is None


def test_failures_are_cached_for_the_call():
    loader = Loader({"a.css": RuntimeError("nope")})
    parsed = sheet('@import "a.css"; @import "a.css";', loader=loader)

    assert loader.calls == ["a.css"]
    first, second = parsed.rules
    assert first.load_error is second.load_error


# Repeat budget and sheet frames.


def test_the_repeat_budget_bounds_repeated_parses():
    text = _padded("p { color: red }", 100_000)
    loader = Loader({"big.css": text})
    parsed = sheet('@import "big.css";' * 300, loader=loader)

    loaded = [
        rule
        for rule in parsed.rules
        if isinstance(rule, ImportRule) and rule.stylesheet is not None
    ]
    assert len(loader.calls) == 1
    assert len(loaded) == 4


def test_small_repeats_stay_in_their_own_layers():
    text = _padded("p { color: red }", 2_000)
    loader = Loader({"a.css": text})
    parsed = sheet(
        '@import "a.css" layer(a);@import "a.css" layer(b);@import "a.css" layer(c);',
        loader=loader,
    )

    stylesheets = [rule.stylesheet for rule in parsed.rules]
    assert all(stylesheet is not None for stylesheet in stylesheets)
    assert [stylesheet.rules[0].layer for stylesheet in stylesheets] == [
        ("a",),
        ("b",),
        ("c",),
    ]
    order = resolver(user_agent=(), author=parsed).layer_order(Origin.AUTHOR)
    assert order == (("a",), ("b",), ("c",))


def test_a_repeat_over_the_budget_is_skipped_like_a_failed_load():
    text = "/*" + "x" * 99_996 + "*/"
    assert len(text) == 100_000
    loader = Loader({"big.css": text})
    parsed = sheet(
        "".join(f'@import "big.css" layer(x{i});' for i in range(1, 6)),
        loader=loader,
    )

    assert parsed.dropped_rules == 0
    assert [rule.stylesheet is not None for rule in parsed.rules] == [
        True,
        True,
        True,
        True,
        False,
    ]
    skipped = parsed.rules[-1]
    assert skipped.load_error is None
    assert skipped.layer == ("x5",)
    order = resolver(user_agent=(), author=parsed).layer_order(Origin.AUTHOR)
    assert order == (("x1",), ("x2",), ("x3",), ("x4",), ("x5",))


def test_a_smaller_repeat_still_fits_after_a_big_one_is_rejected():
    big = "/*" + "x" * 99_996 + "*/"
    small = _padded("p { color: red }", 1_000)
    loader = Loader({"big.css": big, "small.css": small})
    parsed = sheet(
        '@import "big.css" layer(b1);'
        '@import "big.css" layer(b2);'
        '@import "big.css" layer(b3);'
        '@import "big.css" layer(b4);'
        '@import "big.css" layer(b5);'
        '@import "small.css" layer(s1);'
        '@import "small.css" layer(s2);',
        loader=loader,
    )

    big_rules = [rule for rule in parsed.rules if rule.href == "big.css"]
    small_rules = [rule for rule in parsed.rules if rule.href == "small.css"]
    assert [rule.stylesheet is not None for rule in big_rules] == [
        True,
        True,
        True,
        True,
        False,
    ]
    assert [rule.stylesheet is not None for rule in small_rules] == [True, True]


def test_the_repeat_budget_is_shared_across_nested_imports():
    a_text = '@import "b.css";' * 10
    b_text = _padded('@import "c.css";' * 15, 1_000)
    c_text = "/*" + "x" * 4_996 + "*/"
    assert len(c_text) == 5_000
    texts = {"a.css": a_text, "b.css": b_text, "c.css": c_text}
    loader = Loader(texts)
    parsed = sheet('@import "a.css";', loader=loader)

    urls = _loaded_import_urls(parsed)
    first = set()
    distinct = 0
    repeated = 0
    for url in urls:
        if url in first:
            repeated += len(texts[url])
        else:
            first.add(url)
            distinct += len(texts[url])
    assert repeated > 0
    assert repeated <= distinct + IMPORT_REPEAT_ALLOWANCE
    # 1 a, 10 b and 10 * 15 c occurrences; MAX_IMPORTS (256) is not reached,
    # so the missing ones were rejected by the repeat budget.
    assert len(urls) < 1 + 10 + 150


def test_max_imports_still_bounds_small_repeats():
    text = "/*" + "x" * 6 + "*/"
    assert len(text) == 10
    loader = Loader({"a.css": text})
    parsed = sheet('@import "a.css";' * 300, loader=loader)

    loaded = [
        rule
        for rule in parsed.rules
        if isinstance(rule, ImportRule) and rule.stylesheet is not None
    ]
    assert len(loader.calls) == 1
    assert len(loaded) == MAX_IMPORTS


def test_repeated_occurrences_do_not_share_parsed_objects():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet('@import "a.css"; @import "a.css";', loader=loader)

    first, second = parsed.rules
    assert first.stylesheet is not second.stylesheet
    first_rule, second_rule = first.stylesheet.rules[0], second.stylesheet.rules[0]
    assert first_rule is not second_rule
    assert first_rule.raw is not second_rule.raw


def test_an_imported_sheet_holds_its_top_level_rules():
    loader = Loader({"a.css": "@media print { p { color: red } }"})
    parsed = sheet('@import "a.css";', loader=loader)

    (import_rule,) = parsed.rules
    (media_rule,) = import_rule.stylesheet.rules
    assert isinstance(media_rule, MediaRule)
    assert len(media_rule.rules) == 1


def test_only_sheet_frames_build_a_stylesheet(monkeypatch):
    constructions = []
    original = StyleSheet.__init__

    def counting(self, *args, **kwargs):
        constructions.append(self)
        original(self, *args, **kwargs)

    monkeypatch.setattr(StyleSheet, "__init__", counting)
    block = "@media screen { p { color: red } }"
    imports = (
        "@supports (display: block) { p { color: red } }"
        "@layer x { @media print { p { color: red } } }"
    )
    loader = Loader({"a.css": block + imports})
    sheet(f'@import "a.css"; {block} {imports}', loader=loader)

    assert len(constructions) == 2


# Cascade.


def test_an_imported_rule_beats_an_earlier_sheet_and_loses_to_a_later_rule():
    loader = Loader({"a.css": "p { color: red }"})
    earlier = sheet("p { color: green }")
    importing = sheet('@import "a.css"; p { color: blue }', loader=loader)
    child = E("p")

    assert color(child, user_agent=(), author=(earlier, importing)) == BLUE
    assert color(child, user_agent=(), author=(earlier,)) == GREEN


def test_an_imported_rule_beats_an_earlier_sheet():
    loader = Loader({"a.css": "p { color: red }"})
    earlier = sheet("p { color: green }")
    importing = sheet('@import "a.css";', loader=loader)

    assert color(E("p"), user_agent=(), author=(earlier, importing)) == RED


def test_source_order_and_style_rules_order_include_imported_rules():
    loader = Loader({"a.css": "p { color: red }", "b.css": "p { color: green }"})
    parsed = sheet(
        '@import "a.css"; @import "b.css"; p { color: blue }',
        loader=loader,
    )

    assert [rule.source_order for rule in parsed.style_rules()] == [1, 3, 4]
    style_rule = parsed.rules[-1]
    assert style_rule.source_order == 4


def test_the_same_url_imported_twice_applies_at_both_positions():
    loader = Loader({"a.css": "p { margin-top: 1px }"})
    parsed = sheet('@import "a.css"; @import "a.css";', loader=loader)

    first, second = parsed.rules
    assert first.stylesheet.rules[0].source_order == 1
    assert second.stylesheet.rules[0].source_order == 3
    style = resolver(user_agent=(), author=parsed).cascaded_values(E("p"))
    declaration = style["margin-top"]
    assert (declaration.value.value, declaration.value.unit) == (1.0, "px")


def test_media_conditional_imports_apply_only_when_they_match():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet('@import "a.css" print;', loader=loader)

    assert loader.calls == ["a.css"]
    assert "color" not in resolver(user_agent=(), author=parsed).cascaded_values(E("p"))
    assert (
        color(
            E("p"),
            user_agent=(),
            author=parsed,
            media=media.MediaContext(media_type="print"),
        )
        == RED
    )


def test_a_matching_media_import_applies():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet('@import "a.css" screen;', loader=loader)

    assert color(E("p"), user_agent=(), author=parsed) == RED


def test_a_false_supports_import_does_not_apply():
    loader = Loader({"a.css": "p { color: red }"})
    parsed = sheet('@import "a.css" supports((unknown: x));', loader=loader)

    assert "color" not in resolver(user_agent=(), author=parsed).cascaded_values(E("p"))


def test_imports_work_in_user_and_user_agent_sheets():
    user_loader = Loader({"user.css": "p { color: green }"})
    user_agent_loader = Loader({"ua.css": "p { color: blue }"})
    user = sheet('@import "user.css";', origin=Origin.USER, loader=user_loader)
    user_agent = sheet(
        '@import "ua.css";', origin=Origin.USER_AGENT, loader=user_agent_loader
    )
    author = sheet("p { color: red }")

    assert color(E("p"), user_agent=user_agent, user=user, author=author) == RED
    assert color(E("p"), user_agent=user_agent, user=user) == GREEN
    assert color(E("p"), user_agent=user_agent) == BLUE


def test_the_layer_empty_spec_example():
    loader = Loader({"theme.css": "p { color: red }"})
    parsed = sheet(
        "@layer default, theme, components; @import url(theme.css) layer(theme);",
        loader=loader,
    )
    style = resolver(user_agent=(), author=parsed)

    assert style.layer_order() == (("default",), ("theme",), ("components",))
    (import_rule,) = [rule for rule in parsed.rules if isinstance(rule, ImportRule)]
    assert import_rule.layer == ("theme",)
    (imported,) = import_rule.stylesheet.style_rules()
    assert imported.layer == ("theme",)
    assert values.serialize_color(style.computed_style(E("p"))["color"]) == RED


def test_a_failed_import_still_declares_its_layer():
    loader = Loader({"a.css": None})
    parsed = sheet('@import "a.css" layer(foo);', loader=loader)
    style = resolver(user_agent=(), author=parsed)

    assert style.layer_order() == (("foo",),)


def test_a_false_supports_import_does_not_declare_its_layer():
    loader = Loader()
    parsed = sheet(
        '@import "a.css" layer(foo) supports((unknown: x));',
        loader=loader,
    )
    style = resolver(user_agent=(), author=parsed)

    assert style.layer_order() == ()


def test_a_non_matching_media_import_does_not_declare_its_layer():
    loader = Loader()
    parsed = sheet('@import "a.css" layer(foo) print;', loader=loader)
    style = resolver(user_agent=(), author=parsed)

    assert style.layer_order() == ()


def test_layers_through_a_layered_import():
    loader = Loader(
        {
            "b.css": (
                '@import "c.css" layer(z);'
                " @layer y { p { color: blue } }"
                " p { color: green }"
            ),
            "c.css": "p { color: red }",
        }
    )
    parsed = sheet('@import "b.css" layer(x);', loader=loader)
    style = resolver(user_agent=(), author=parsed)

    (b_rule,) = parsed.rules
    b_sheet = b_rule.stylesheet
    c_rule, layer_y, b_style = b_sheet.rules
    assert b_style.layer == ("x",)
    assert layer_y.layer == ("x", "y")
    assert c_rule.layer == ("x", "z")
    (c_style,) = c_rule.stylesheet.style_rules()
    assert c_style.layer == ("x", "z")
    assert style.layer_order() == (("x", "z"), ("x", "y"), ("x",))


def test_an_unlayered_import_inside_a_layered_import_stays_in_the_outer_layer():
    loader = Loader(
        {
            "b.css": '@import "c.css"; p { color: green }',
            "c.css": "p { color: red }",
        }
    )
    parsed = sheet('@import "b.css" layer(x);', loader=loader)

    (b_rule,) = parsed.rules
    c_rule, b_style = b_rule.stylesheet.rules
    assert b_style.layer == ("x",)
    (c_style,) = c_rule.stylesheet.style_rules()
    assert c_style.layer == ("x",)


def test_a_layered_import_past_the_depth_limit_is_invalid():
    segments = ".".join(["a"] * (MAX_LAYER_DEPTH - 1))
    loader = Loader({"b.css": '@import "c.css" layer(z);'})
    parsed = sheet(
        f'@import "b.css" layer({segments});',
        loader=loader,
    )

    # b's rules are at depth 31; c's layered import would reach 32 and is valid.
    (b_rule,) = parsed.rules
    (c_rule,) = b_rule.stylesheet.rules
    assert c_rule.layer == (*b_rule.layer, "z")

    # One more segment in b's own import would pass the limit.
    too_deep = ".".join(["a"] * MAX_LAYER_DEPTH)
    parsed = sheet(f'@import "b.css" layer({too_deep});', loader=loader)
    (b_rule,) = parsed.rules
    assert b_rule.layer == tuple(["a"] * MAX_LAYER_DEPTH)
    assert b_rule.stylesheet.rules == []
    assert b_rule.stylesheet.dropped_rules == 1


# Randomized: imported sheets against the same text inlined by hand.


_PROPERTIES = [
    ("display", ("inline", "block", "none")),
    ("color", ("red", "green", "blue")),
    ("margin-top", ("0", "1px", "2px")),
    ("margin", ("1px", "2px")),
    ("--x", ("1px", "2px", "foo")),
]

_LAYER_NAMES = ("a", "b", "c")

_IMPORT_LAYERS = (None, "", "a", "b", "c", "a.b")
_IMPORT_SUPPORTS = (None, "(display: block)", "(unknown: x)", "display: block")
_IMPORT_MEDIA = ("", "screen", "print")


def _random_declaration(rng):
    name, choices = rng.choice(_PROPERTIES)
    value = rng.choice(choices)
    if rng.random() < 0.4:
        value = rng.choice(["revert", "revert-layer", "initial", "inherit", "unset"])
    important = " !important" if rng.random() < 0.25 else ""
    return f"{name}: {value}{important}"


def _random_rule(rng):
    selector = rng.choice(["p", "div", "*", ".x", "p.x"])
    declarations = "; ".join(_random_declaration(rng) for _ in range(rng.randrange(4)))
    return f"{selector} {{{declarations}}}"


def _random_layer_name(rng):
    count = 1 + (1 if rng.random() < 0.3 else 0)
    return ".".join(rng.choice(_LAYER_NAMES) for _ in range(count))


def _random_layer_content(rng, depth):
    parts = []
    for _ in range(rng.randrange(1, 4)):
        roll = rng.random()
        if roll < 0.6 or depth == 0:
            parts.append(_random_rule(rng))
        elif roll < 0.8:
            parts.append(
                f"@layer {_random_layer_name(rng)}"
                f" {{ {_random_layer_content(rng, depth - 1)} }}"
            )
        else:
            parts.append(f"@layer {{ {_random_layer_content(rng, depth - 1)} }}")
    return " ".join(parts)


def _random_imports(rng, targets):
    imports = []
    for _ in range(rng.randrange(3)):
        imports.append(
            (
                rng.choice(targets),
                rng.choice(_IMPORT_LAYERS),
                rng.choice(_IMPORT_SUPPORTS),
                rng.choice(_IMPORT_MEDIA),
            )
        )
    return imports


def _format_import(record):
    target, layer, condition, media_text = record
    text = f'@import "{target}"'
    if layer is not None:
        text += " layer" if layer == "" else f" layer({layer})"
    if condition is not None:
        text += f" supports({condition})"
    if media_text:
        text += f" {media_text}"
    return text + ";"


def _format_sheet(imports, body):
    return " ".join([_format_import(record) for record in imports] + [body])


def _inlined_import(record, target_text, skipped):
    """Inline one import, wrapped in its layer and conditions.

    ``skipped`` means the import is cyclic or past the limit, so its contents
    are missing; a matching layered import still declares its layer.
    """
    _, layer, condition, media_text = record
    if skipped:
        text = ""
    else:
        text = target_text
        if not text:
            return ""

    if layer is not None:
        name = "" if layer == "" else layer
        text = f"@layer {name} {{ {text} }}"
    if condition is not None:
        wrapped = condition if condition.startswith("(") else f"({condition})"
        text = f"@supports {wrapped} {{ {text} }}"
    if media_text:
        text = f"@media {media_text} {{ {text} }}"
    return text


def _build_inlined(name, sheets, chain, count, limit):
    imports, body = sheets[name]
    parts = []
    for record in imports:
        target = record[0]
        if target in chain or count[0] >= limit:
            parts.append(_inlined_import(record, "", True))
            continue
        count[0] += 1
        inner = _build_inlined(target, sheets, (*chain, target), count, limit)
        parts.append(_inlined_import(record, inner, False))
    parts.append(body)
    return " ".join(part for part in parts if part)


def _canonical(declaration):
    value = declaration.value
    if isinstance(value, (list, tuple)):
        return ("raw", parser.source_text(value))
    return ("value", value)


def test_cascaded_values_agrees_with_inlined_imports():
    module_names = ("m0.css", "m1.css", "m2.css", "m3.css")
    for seed in range(300):
        rng = random.Random(seed)
        sheets = {}
        for name in module_names:
            imports = _random_imports(rng, (*module_names, "root.css"))
            body = _random_layer_content(rng, 2)
            sheets[name] = (imports, body)
        root_imports = _random_imports(rng, (*module_names, "root.css"))
        root_body = _random_layer_content(rng, 2)
        sheets["root.css"] = (root_imports, root_body)

        loader = Loader({name: _format_sheet(*sheets[name]) for name in module_names})
        imported = sheet(
            _format_sheet(root_imports, root_body),
            base_url="root.css",
            loader=loader,
        )
        inlined = sheet(
            _build_inlined("root.css", sheets, ("root.css",), [0], MAX_IMPORTS)
        )

        child = E("p", {"class": "x"})
        E("div", {"class": "x"}, child)
        actual_style = resolver(user_agent=(), author=imported)
        inlined_style = resolver(user_agent=(), author=inlined)
        actual = {
            name: _canonical(declaration)
            for name, declaration in actual_style.cascaded_values(child).items()
        }
        expected = {
            name: _canonical(declaration)
            for name, declaration in inlined_style.cascaded_values(child).items()
        }

        assert actual == expected, f"seed {seed}"


# Adversarial.


def _best_time(operation, runs=3):
    best = None
    gc.disable()
    try:
        for _ in range(runs):
            gc.collect()
            start = time.perf_counter()
            operation()
            elapsed = time.perf_counter() - start
            if best is None or elapsed < best:
                best = elapsed
    finally:
        gc.enable()
    return best


def test_a_256_deep_import_chain_does_not_recurse():
    calls = []

    def loader(url):
        calls.append(url)
        index = int(url)
        return f'@import "{index + 1}"; p {{ color: red }}'

    parsed = sheet('@import "0";', loader=loader)

    assert len(calls) == MAX_IMPORTS
    rule = parsed.rules[0]
    depth = 0
    while rule.stylesheet is not None:
        depth += 1
        rule = rule.stylesheet.rules[0]
    assert depth == MAX_IMPORTS


def test_a_fan_out_import_bomb_stays_bounded():
    calls = []

    def loader(url):
        calls.append(url)
        index = int(url)
        return " ".join(f'@import "{index * 10 + offset}";' for offset in range(1, 11))

    elapsed = _best_time(lambda: sheet('@import "0";', loader=loader), runs=1)

    assert len(calls) == MAX_IMPORTS
    assert elapsed < 2.0


def test_deeply_nested_parentheses_in_supports_are_rejected_quickly():
    source = '@import "a.css" supports(' + "(" * 10_000 + ")" * 10_000 + ");"
    start = time.perf_counter()
    parsed = sheet(source)
    elapsed = time.perf_counter() - start

    assert parsed.dropped_rules == 1
    assert elapsed < 1.0


def test_deeply_nested_parentheses_in_the_media_list_are_not_all_quickly():
    source = '@import "a.css" ' + "(" * 10_000 + ")" * 10_000 + ";"
    start = time.perf_counter()
    parsed = sheet(source)
    elapsed = time.perf_counter() - start

    (rule,) = parsed.rules
    assert parsed.dropped_rules == 0
    assert not rule.media.matches(media.MediaContext())
    assert elapsed < 1.0


def test_a_10000_segment_layer_name_is_rejected_quickly():
    name = ".".join(["a"] * 10_000)
    source = f'@import "a.css" layer({name});'
    start = time.perf_counter()
    parsed = sheet(source)
    elapsed = time.perf_counter() - start

    assert parsed.dropped_rules == 1
    assert parsed.rules == []
    assert elapsed < 1.0
