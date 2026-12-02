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

sheet = css.parse_stylesheet(text, origin=css.Origin.AUTHOR)
decls = css.parser.parse_declaration_list("color: red; margin: 0 auto")

sel = css.selectors.compile("ul > li:not(.done)")
sel.matches(element)  # bool
sel.select(root)  # iterator in document order
sel.specificity  # (a, b, c)

styler = css.StyleResolver(
    user_agent=css.default_stylesheet(),
    author=[sheet],
)
cascaded = styler.cascaded_values(element)  # {property: Declaration}
cascaded["display"].value  # still component values; step 3b computes values
styler.matched_rules(element)  # lowest precedence first, inline style last

# css.StyleResolver.computed_style() is roadmap step 3b.
```

## Internal structure

```
fastenough/css/
  __init__.py
  tokenizer.py       CSS Syntax Level 3 tokenizer
  parser.py          stylesheet / rule / declaration parsing, component values
  selectors.py       selector parser and matcher, rule-index helper
  stylesheet.py      Origin, StyleSheet, StyleRule, default_stylesheet
  cascade.py         StyleResolver, MatchedRule, rule index
  data/default_css/html.css
  values/            planned: per-property value grammars and computed values
  properties.py      planned: property table
  media.py           planned: media queries
```

`tokenizer.py` and `parser.py` are not exported from `fastenough/css/__init__.py`; the package exports the stylesheet and cascade names (`parse_stylesheet`, `StyleSheet`, `StyleRule`, `Origin`, `StyleResolver`, `default_stylesheet`). `css.parse_stylesheet` returns a `StyleSheet`; `css.parser.parse_stylesheet` keeps returning the raw rule list.

## Current state

- `css.selectors` exists (`src/fastenough/css/selectors.py`): type, universal, id, class and attribute selectors (all operators, `i`/`s` flags), all four combinators, selector lists, `:root`, `:first-child`, `:last-child`, `:only-child`, the `-of-type` variants, `:nth-child()`, `:nth-last-child()`, `:nth-of-type()`, `:nth-last-of-type()`, `:not()`, `:is()`, `:where()`, `:link`, `:any-link` (HTML `a` and `area` with an `href`) and `:visited` (never matches: there is no history), and specificity. Anything else raises `SelectorError` instead of silently matching nothing. `compile()` is cached. Type selectors and attribute names are case-insensitive for HTML elements and case-sensitive for foreign elements, read through the optional `namespace_uri` protocol property (ADR 0011); namespace prefixes raise `SelectorError`. `ComplexSelector.rightmost_keys()` exposes the id, classes and type name of the rightmost compound for the cascade's rule index. `dom` uses the engine for its query methods. Tests run it against a fake element class, which keeps it independent of `dom`.
- `css/tokenizer.py` (roadmap step 1): a pure Python CSS Syntax Level 3 tokenizer following the Editor's Draft, standard library only. `tokenize(text, *, unicode_ranges_allowed=False)` preprocesses code points (CRLF/CR/FF to LF, NULL and surrogates to U+FFFD) and returns a flat list of tokens. There is one class per token type with `__slots__`: `IdentToken`, `FunctionToken`, `AtKeywordToken`, `HashToken` (`value`, `is_id`), `StringToken`, `BadStringToken`, `URLToken`, `BadURLToken`, `DelimToken`, `NumberToken`, `PercentageToken`, `DimensionToken` (`value`, `is_integer`, `unit`), `UnicodeRangeToken` (`start`, `end`), `WhitespaceToken`, `CDOToken`, `CDCToken`, the three punctuation tokens and the six bracket tokens. Every token keeps `source_text`, the exact slice of the preprocessed input it was consumed from, so concatenating tokens reproduces comment-free input. Only the three numeric tokens also keep `representation` with the spec's meaning, the number part as written (`5%` has `representation` `"5"` and `source_text` `"5%"`). Comments are consumed and dropped, as in the spec. Tokenizer-level parse errors that the suite represents as nodes (unterminated string or URL at EOF) are returned as `ParseError` nodes right after the token. The tokenizer loops advance the position on every iteration and never recurse, so it is linear and safe on adversarial input.
- `css/parser.py` (roadmap step 1): the parser entry points and `consume` algorithms, including all block, function, rule and declaration recovery. Component values are tokens, `SimpleBlock` (`type` is `"{}"`, `"[]"` or `"()"`, plus `content` and `closed`) and `Function` (`name`, `arguments`, `closed`). `source_text(component_values)` serializes a list of component values back to CSS text, recursing into blocks and functions and omitting a closing bracket when the input ended first; the round trip holds for comment-free input. Rules are `QualifiedRule(prelude, content)`, `AtRule(name, prelude, content)` (`content` is `None` for statement at-rules) and `Declaration(name, value, important)`. A rule's `content` is the raw list of component values between its braces, not a parsed declaration list: `parse_block_contents(content)` turns it into declarations and nested rules, and a block's token extent is the same either way, so the cascade can interpret nested rules when it needs them. `ParseError(kind)` nodes appear in result lists where the draft drops an invalid construct (`"invalid"`), and single-item entry points return `ParseError("empty" | "invalid" | "extra-input")` instead of raising. Nested blocks and functions use an explicit stack, so 100,000 levels of nesting parse without `RecursionError`. Entry points: `parse_stylesheet`, `parse_stylesheet_contents`, `parse_rule_list`, `parse_rule`, `parse_declaration`, `parse_declaration_list`, `parse_block_contents`, `parse_component_value`, `parse_component_value_list`, `parse_comma_separated_component_values` and `parse_unicode_range_descriptor`; each accepts a string, a token stream or a list of tokens/component values, and each is named after the draft's algorithm.
- The parser implements the current Editor's Draft (2026), not the 2021 Candidate Recommendation the suite was written against. The differences that show up in conformance are "parse a list of declarations" dropping at-rules, unicode-range tokens being opt-in, declaration value whitespace being discarded (and a declaration's terminating semicolon ending "parse a declaration"); the expected-failures file groups each case by cause.
- Conformance against [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) (commit `203ce36b`): 125 of 177 run cases pass, 52 are expected failures. Per file: `component_value_list` 38/50, `one_component_value` 9/10, `declaration_list` 7/10, `one_declaration` 13/21, `blocks_contents` 13/13, `rule_list` 15/15, `one_rule` 14/14, `stylesheet` 16/16, `stylesheet_bytes` 0/28 (deferred). The expected failures are grouped in `tests/css/conformance/expected_failures.txt`: optional unicode ranges (9), selector match operators that are not CSS Syntax tokens (2), unmatched closing tokens kept as component values (2), at-rules dropped by "parse a list of declarations" (3), declaration whitespace and semicolon handling (8), and byte stream decoding (28).
- `css/stylesheet.py` (roadmap step 3a): `Origin` (`USER_AGENT`, `USER`, `AUTHOR`), `StyleRule` (compiled selector, prelude text, declarations in source order, source index, raw `QualifiedRule`) and `StyleSheet` (origin, rules, `dropped_rules`). `parse_stylesheet(text, origin=Origin.AUTHOR)` compiles each qualified rule's prelude through `parser.source_text`; a rule whose selector raises `SelectorError` is dropped and counted, at-rules stay in the rule list untouched, and declaration property names are lowercased except custom properties. Duplicates and nested rules: duplicates are kept for the cascade, nested rules are ignored in 3a. `default_stylesheet()` loads `html.css` from `importlib.resources` as a `USER_AGENT` sheet, parsed once (`functools.cache`).
- `css/cascade.py` (roadmap step 3a): `StyleResolver(user_agent=default_stylesheet(), user=(), author=())` implements origin and importance (user agent normal, user normal, author normal, author important, user important, user agent important), the `style` attribute (author origin, above all selectors in its tier), specificity of the most specific matching complex selector, and source order across and within stylesheets. `cascaded_values(element)` returns the winning `Declaration` per property as `{name: Declaration}`; values stay parsed component values, without inheritance or the property table (3b). `matched_rules(element)` returns every matching rule in cascade order (lowest precedence first) with its stylesheet, rule, index and matched specificity, plus the inline style as a last pseudo-entry (`inline=True`, no stylesheet or rule). The resolver indexes each complex selector by its rightmost id, class or type name (else a universal bucket) once per resolver, and caches matches per element by identity; mutation invalidation is a later concern.
- The user-agent stylesheet (`src/fastenough/css/data/default_css/html.css`) is derived from section 15 (Rendering) of the HTML Standard, with its copyright and BSD 3-Clause licence notice in the header. It uses physical properties for horizontal-tb left-to-right text, omits quirks-mode-only rules, and splits selector lists so the supported part survives; rules with only unsupported selectors stay in the file for later. It parses with no top-level `ParseError`, compiles to 127 style rules, and 19 rules are dropped for unsupported selectors; tests pin both counts. `@namespace` and `@media` are kept but not applied yet.
- Benchmarks (`tools/bench_css.py`, `tools/bench_cascade.py`, best of 5, development machine): tokenizing the 1 MB synthetic stylesheet takes 0.49 s and `parse_stylesheet` 0.69 s; tokenizing 1 MB of the shipped user-agent stylesheet takes 0.47 s and parsing it 0.76 s. Cascading all 40,601 elements of the 1 MB synthetic page against a 1,000-rule author stylesheet takes 2.8-5.5 s across runs. Absolute times depend on the machine; the scaling tests compare N with 4N. There is no budget yet.

## Testing

- `tests/css/conformance/test_syntax.py` runs the vendored [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite: one parametrized case per upstream (input, expected) pair, with ids such as `stylesheet-3` (file stem plus pair index). `to_json.py` next to it converts parsed objects to the suite's JSON representation. Cases we do not pass are in `expected_failures.txt`, grouped by cause and marked `xfail(strict=True)`. Run the suite with `pytest -m conformance`, or one case with `pytest "tests/css/conformance/test_syntax.py::test_syntax[stylesheet-3]"`.
- `tests/css/test_tokenizer.py` and `tests/css/test_parser.py` cover what the suite does not: CRLF/CR/FF and NULL/surrogate preprocessing, escapes at end of input, quoted and bad URLs, number representations, `source_text` round trips (including randomized comment-free input and unclosed blocks/functions at EOF), unicode ranges with and without the tokenizer flag, `!important` with whitespace and comments, nested rules through `parse_block_contents`, `ParseError` placement, 100,000-deep nesting, a randomized no-input-raises test, and N versus 4N scaling with best-of-N timings.
- `tests/css/test_stylesheet.py` and `tests/css/test_cascade.py` cover the stylesheet object and every cascade rule: origin and importance order, inline styles versus id/important rules, specificity of the matching complex selector in a list, source order across and within sheets, duplicate declarations, dropped selectors, custom property case, the matched-rules pseudo-entry, and the rule index checked against brute-force matching (including SVG name case). They use a fake element class; a few integration tests parse real HTML with `dom`.
- `tests/css/test_default_stylesheet.py` pins the spec-derived user-agent sheet's parse, compiled and dropped rule counts and checks `display` and link colors through the cascade. `tests/css/test_cascade_scaling.py` checks N versus 4N elements and N versus 4N non-matching rules.
- The vendored data is in `tests/data/css-parsing-tests/`; its `SOURCE` records the upstream commit. `color_*.json` (cascade, step 3) and `An+B.json` (selector engine) are vendored but not run here.

## Roadmap

1. ~~Tokenizer and parser, tested against the [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite.~~ Done (`css/tokenizer.py` and `css/parser.py`, 125 of 177 run cases pass, 52 grouped expected failures, deep nesting and linear-time scaling tests, `tools/bench_css.py`).
   Deferred from this step: byte stream decoding (`stylesheet_bytes.json`), which needs the WHATWG Encoding label table and the `@charset` sniffing rules; it belongs with the stylesheet loader in step 3.
2. ~~Selector engine, then switch `dom` from `cssselect` to it.~~ Done. Remaining: dynamic pseudo-classes (`:hover`, `:focus`, form states) through optional protocol methods, `:empty`, `:has()`, namespace prefixes in selectors, `:nth-child(An+B of S)`.
3. Cascade and computed values for the properties needed by block and inline layout.
   3a. ~~Token `source_text`, `parser.source_text`, a spec-derived user-agent sheet, the stylesheet object, the cascade, matched rules and the rule index.~~ Done (`css/stylesheet.py`, `css/cascade.py`, `tools/bench_cascade.py`).
   3b. Next: the property table; inheritance; `inherit`/`initial`/`unset`; value parsing for the supported properties; computed values for `display`, box model, `color`, `background-color`, font properties, `width`/`height` and `position` (static only at first); the `color_*.json` conformance files; and wiring computed styles into `dom` (`Element.computed_style`).
4. `@media` evaluation, then more properties as `renderer` needs them.

## Consumers outside the browser

The planned sibling projects in [../architecture.md](../architecture.md#planned-sibling-projects) put two requirements on this module beyond what the renderer needs. The above-the-fold CSS generator needs the cascade to report which rules matched an element (with each rule's stylesheet and source position), which `StyleResolver.matched_rules` provides, and needs rules to serialize back to CSS text inside their wrapping at-rules, for which tokens keep their exact `source_text`. The HTML to PDF generator needs print media and CSS Paged Media (`@page`, page break properties).

## Open questions

- How to handle incremental style invalidation when the DOM mutates (start with recomputing everything, then add invalidation by selector features). The cascade caches per element by identity, so a mutation currently needs a new `StyleResolver`.
- Nested style rules: `parse_block_contents` returns them, but the stylesheet model ignores them in 3a. The cascade needs a nested-rule representation and the `&` selector before they can take part.
- `@media` evaluation is roadmap step 4. The user-agent sheet keeps its `@media (scripting)` block, which should not apply until there is scripting, and any future `@media` rules.
- Quirks-mode-only rules are omitted from the user-agent sheet because the cascade has no document mode yet. When `Document.mode` is available, the spec's quirks sections can be added back.
- `css/selectors.py` has its own small scanner for selectors. It was left untouched in step 1; a follow-up can rebuild it on `css.tokenizer` (and then support escapes uniformly), after the selector engine's Level 4 work.
- Custom property values keep their component values; their original text (`var()` substitution) is not stored yet. `parse_unicode_range_descriptor` exists for the descriptor consumer, but "consume a declaration" does not automatically re-tokenize `unicode-range` values, because property/descriptor interpretation belongs to step 3.
