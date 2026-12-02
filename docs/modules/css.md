# `fastenough.css`

## Purpose

Parse CSS and compute styles for a document tree. It is usable on its own, for example to parse and rewrite stylesheets, or to match selectors against any tree that implements the element protocol (not only `fastenough.dom`).

## Scope

In scope:

- Tokenizer and parser following CSS Syntax Level 3 (stylesheets, rules, at-rules, declarations, component values), with spec error recovery.
- A selector engine (`css.selectors`): parsing and matching for Selectors Level 3, then the commonly used Level 4 features (`:is`, `:where`, `:not` with lists, `:has` later). Specificity calculation. This replaces `cssselect`.
- Cascade: origins (user agent, user, author), `!important`, specificity, source order, inline styles, and inheritance.
- Value parsing and computed values for supported properties (lengths, colors, keywords, percentages, `inherit`/`initial`/`unset`). Layout-dependent values (used values) are resolved by `renderer`.
- `@media` evaluation against a media context supplied by the caller (viewport size, media type such as `screen` or a text-mode equivalent).
- The user-agent stylesheet (`css/data/default_css/html.css`), loaded via `importlib.resources`.

Out of scope:

- Fetching stylesheets or `@import` targets (the caller supplies a loader).
- Layout and painting (`renderer`).
- The CSSOM exposed to JavaScript (`webapi` builds it on top of this module's objects).

## Dependencies

Python standard library and `fastenough.utils`. Must not import `dom` or any other module: everything it needs from a tree goes through the element protocol.

## Element protocol

Illustrative, not final. This is the contract that lets `css` work with any tree.

```python
class SelectableElement(Protocol):
    @property
    def local_name(self) -> str: ...
    @property
    def namespace_uri(self) -> str | None: ...  # optional; absent means HTML
    @property
    def parent_element(self) -> "SelectableElement | None": ...
    @property
    def previous_element_sibling(self) -> "SelectableElement | None": ...
    @property
    def next_element_sibling(self) -> "SelectableElement | None": ...
    def get_attribute(self, name: str) -> str | None: ...
    def element_children(self) -> Iterable["SelectableElement"]: ...
    # optional state for dynamic pseudo-classes; defaults to False when absent
    def is_hovered(self) -> bool: ...
    def is_focused(self) -> bool: ...
```

`local_name` is the tag name as stored: lowercase for HTML elements, case-preserved for foreign ones. `namespace_uri` is optional; an element without the property, or one whose namespace is the HTML namespace, is treated as HTML. Type selectors and attribute selector names match ASCII case-insensitively against HTML elements and case-sensitively against foreign elements, so `foreignObject` matches an SVG element and `foreignobject` does not. Namespace prefixes in selectors (`svg|rect`) are not supported. See [ADR 0011](../adr/0011-element-namespaces.md).

## Public API sketch

```python
from fastenough import css

sheet = css.parse_stylesheet(text, origin=css.Origin.AUTHOR, base_url=url)
decls = css.parse_declarations("color: red; margin: 0 auto")

sel = css.selectors.compile("ul > li:not(.done)")
sel.matches(element)  # bool
sel.select(root)  # iterator in document order
sel.specificity  # (a, b, c)

styler = css.StyleResolver(
    user_agent=css.default_stylesheet(),
    author=[sheet],
    media=css.MediaContext(width=1024, height=768, media_type="screen"),
)
style = styler.computed_style(element)  # ComputedStyle, read-only mapping
style["display"], style["color"]
```

## Internal structure

```
fastenough/css/
  __init__.py
  tokenizer.py       CSS Syntax Level 3 tokenizer
  parser.py          stylesheet / rule / declaration parsing, component values
  selectors.py       selector parser and matcher
  data/default_css/html.css
  values/            planned: per-property value grammars and computed values
  properties.py      planned: property table
  cascade.py         planned: StyleResolver, rule indexing
  media.py           planned: media queries
```

`tokenizer.py` and `parser.py` are not exported from `fastenough/css/__init__.py`. The `css.parse_stylesheet` name in the API sketch is reserved for the later stylesheet object with origins and media; for now callers import `fastenough.css.parser` directly.

## Current state

- `css.selectors` exists (`src/fastenough/css/selectors.py`): type, universal, id, class and attribute selectors (all operators, `i`/`s` flags), all four combinators, selector lists, `:root`, `:first-child`, `:last-child`, `:only-child`, the `-of-type` variants, `:nth-child()`, `:nth-last-child()`, `:nth-of-type()`, `:nth-last-of-type()`, `:not()`, `:is()`, `:where()`, and specificity. Anything else raises `SelectorError` instead of silently matching nothing. `compile()` is cached. Type selectors and attribute names are case-insensitive for HTML elements and case-sensitive for foreign elements, read through the optional `namespace_uri` protocol property (ADR 0011); namespace prefixes raise `SelectorError`. `dom` uses it for its query methods. Tests run it against a fake element class, which keeps it independent of `dom`.
- `css/tokenizer.py` (roadmap step 1): a pure Python CSS Syntax Level 3 tokenizer following the Editor's Draft, standard library only. `tokenize(text, *, unicode_ranges_allowed=False)` preprocesses code points (CRLF/CR/FF to LF, NULL and surrogates to U+FFFD) and returns a flat list of tokens. There is one class per token type with `__slots__`: `IdentToken`, `FunctionToken`, `AtKeywordToken`, `HashToken` (`value`, `is_id`), `StringToken`, `BadStringToken`, `URLToken`, `BadURLToken`, `DelimToken`, `NumberToken`, `PercentageToken`, `DimensionToken` (`value`, `is_integer`, `unit`), `UnicodeRangeToken` (`start`, `end`), `WhitespaceToken`, `CDOToken`, `CDCToken`, the three punctuation tokens and the six bracket tokens. Every token keeps `representation`, the source text it was consumed from, because the draft needs it for numeric tokens and the unicode-range descriptor. Comments are consumed and dropped, as in the spec. Tokenizer-level parse errors that the suite represents as nodes (unterminated string or URL at EOF) are returned as `ParseError` nodes right after the token. The tokenizer loops advance the position on every iteration and never recurse, so it is linear and safe on adversarial input.
- `css/parser.py` (roadmap step 1): the parser entry points and `consume` algorithms, including all block, function, rule and declaration recovery. Component values are tokens, `SimpleBlock` (`type` is `"{}"`, `"[]"` or `"()"`, plus `content`) and `Function` (`name`, `arguments`). Rules are `QualifiedRule(prelude, content)`, `AtRule(name, prelude, content)` (`content` is `None` for statement at-rules) and `Declaration(name, value, important)`. A rule's `content` is the raw list of component values between its braces, not a parsed declaration list: `parse_block_contents(content)` turns it into declarations and nested rules, and a block's token extent is the same either way, so the cascade can interpret nested rules when it needs them. `ParseError(kind)` nodes appear in result lists where the draft drops an invalid construct (`"invalid"`), and single-item entry points return `ParseError("empty" | "invalid" | "extra-input")` instead of raising. Nested blocks and functions use an explicit stack, so 100,000 levels of nesting parse without `RecursionError`. Entry points: `parse_stylesheet`, `parse_stylesheet_contents`, `parse_rule_list`, `parse_rule`, `parse_declaration`, `parse_declaration_list`, `parse_block_contents`, `parse_component_value`, `parse_component_value_list`, `parse_comma_separated_component_values` and `parse_unicode_range_descriptor`; each accepts a string, a token stream or a list of tokens/component values, and each is named after the draft's algorithm.
- The parser implements the current Editor's Draft (2026), not the 2021 Candidate Recommendation the suite was written against. The differences that show up in conformance are "parse a list of declarations" dropping at-rules, unicode-range tokens being opt-in, declaration value whitespace being discarded (and a declaration's terminating semicolon ending "parse a declaration"); the expected-failures file groups each case by cause.
- Conformance against [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) (commit `203ce36b`): 125 of 177 run cases pass, 52 are expected failures. Per file: `component_value_list` 38/50, `one_component_value` 9/10, `declaration_list` 7/10, `one_declaration` 13/21, `blocks_contents` 13/13, `rule_list` 15/15, `one_rule` 14/14, `stylesheet` 16/16, `stylesheet_bytes` 0/28 (deferred). The expected failures are grouped in `tests/css/conformance/expected_failures.txt`: optional unicode ranges (9), selector match operators that are not CSS Syntax tokens (2), unmatched closing tokens kept as component values (2), at-rules dropped by "parse a list of declarations" (3), declaration whitespace and semicolon handling (8), and byte stream decoding (28).
- Benchmark (`tools/bench_css.py`, best of 5, development machine): tokenizing the 1 MB synthetic stylesheet takes 0.49-0.50 s and `parse_stylesheet` 0.70-0.72 s; tokenizing 1 MB of the shipped user-agent stylesheet takes 0.35-0.36 s and parsing it 0.52-0.55 s. Absolute times depend on the machine; the scaling tests compare N with 4N. There is no budget yet.
- The user-agent stylesheet (`src/fastenough/css/data/default_css/html.css`, from WebKit/KHTML, LGPL header retained) parses with no top-level `ParseError` and yields 165 rules; a test asserts both.

## Testing

- `tests/css/conformance/test_syntax.py` runs the vendored [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite: one parametrized case per upstream (input, expected) pair, with ids such as `stylesheet-3` (file stem plus pair index). `to_json.py` next to it converts parsed objects to the suite's JSON representation. Cases we do not pass are in `expected_failures.txt`, grouped by cause and marked `xfail(strict=True)`. Run the suite with `pytest -m conformance`, or one case with `pytest "tests/css/conformance/test_syntax.py::test_syntax[stylesheet-3]"`.
- `tests/css/test_tokenizer.py` and `tests/css/test_parser.py` cover what the suite does not: CRLF/CR/FF and NULL/surrogate preprocessing, escapes at end of input, quoted and bad URLs, number representations, unicode ranges with and without the tokenizer flag, `!important` with whitespace and comments, nested rules through `parse_block_contents`, `ParseError` placement, 100,000-deep nesting, a randomized no-input-raises test, the shipped user-agent stylesheet and N versus 4N scaling.
- The vendored data is in `tests/data/css-parsing-tests/`; its `SOURCE` records the upstream commit. `color_*.json` (cascade, step 3) and `An+B.json` (selector engine) are vendored but not run here.

## Roadmap

1. ~~Tokenizer and parser, tested against the [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite.~~ Done (`css/tokenizer.py` and `css/parser.py`, 125 of 177 run cases pass, 52 grouped expected failures, deep nesting and linear-time scaling tests, `tools/bench_css.py`).
   Deferred from this step: byte stream decoding (`stylesheet_bytes.json`), which needs the WHATWG Encoding label table and the `@charset` sniffing rules; it belongs with the stylesheet loader in step 3.
2. ~~Selector engine, then switch `dom` from `cssselect` to it.~~ Done. Remaining: dynamic pseudo-classes (`:hover`, `:focus`, form states) through optional protocol methods, `:empty`, `:has()`, namespace prefixes in selectors, `:nth-child(An+B of S)`.
3. Cascade and computed values for the properties needed by block and inline layout: `display`, box model, `color`, `background-color`, font properties, `width`/`height`, `position` (static only at first).
4. `@media`, then more properties as `renderer` needs them.

## Consumers outside the browser

The planned sibling projects in [../architecture.md](../architecture.md#planned-sibling-projects) put two requirements on this module beyond what the renderer needs. The above-the-fold CSS generator needs the cascade to report which rules matched an element (with each rule's stylesheet and source position) and needs rules to serialize back to CSS text inside their wrapping at-rules, so tokens must keep their exact source text. The HTML to PDF generator needs print media and CSS Paged Media (`@page`, page break properties).

## Open questions

- How to handle incremental style invalidation when the DOM mutates (start with recomputing everything, then add invalidation by selector features).
- Whether to keep the WebKit-derived UA stylesheet (LGPL) or write one from the HTML spec's rendering section. Licensing compatibility with GPLv3 is fine, but a spec-derived sheet may be easier to keep in sync.
- `css/selectors.py` has its own small scanner for selectors. It was left untouched in step 1; a follow-up can rebuild it on `css.tokenizer` (and then support escapes uniformly), after the selector engine's Level 4 work.
- Custom property values keep their component values; their original text (`var()` substitution) is not stored yet. `parse_unicode_range_descriptor` exists for the descriptor consumer, but "consume a declaration" does not automatically re-tokenize `unicode-range` values, because property/descriptor interpretation belongs to step 3.
