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
    viewport=(1280, 720),  # for vw/vh/vmin/vmax
)
cascaded = styler.cascaded_values(element)  # {longhand: LonghandDeclaration}
cascaded["margin-top"].value  # specified value, after shorthand expansion
styler.matched_rules(element)  # lowest precedence first, inline style last

style = styler.computed_style(element)  # css.ComputedStyle, a read-only Mapping
style["font-size"]  # computed value, float pixels
style["width"]  # Percentage, resolved later by the renderer

# Value-level API, usable without the cascade (for example by a sanitizer):
css.properties.is_supported("border-color")  # bool
css.properties.parse_declaration("margin", "0 auto")  # dict or None
css.values.parse_color(css.parser.parse_component_value_list("#abc"))
css.values.serialize_color(color)  # "rgb(170, 187, 204)"

# Media queries, usable without a stylesheet:
media = css.media.parse_media_query_list("screen and (min-width: 600px)")
media.matches(css.media.MediaContext(width=1000, height=800))  # True
str(media)  # normalized query text
```

## Internal structure

```
fastenough/css/
  __init__.py
  tokenizer.py       CSS Syntax Level 3 tokenizer
  parser.py          stylesheet / rule / declaration parsing, component values
  selectors.py       selector parser and matcher, rule-index helper
  values.py          Length, Percentage, Color, value parsers, color serialization
  properties.py      property table, shorthand expansion, computed-value functions
  stylesheet.py      Origin, StyleSheet, StyleRule, MediaRule, default_stylesheet
  cascade.py         StyleResolver, ComputedStyle, MatchedRule, rule index
  media.py           MediaContext, media query parsing, evaluation and serialization
  data/default_css/html.css
```

`tokenizer.py` and `parser.py` are not exported from `fastenough/css/__init__.py`; the package exports the stylesheet and cascade names (`parse_stylesheet`, `StyleSheet`, `StyleRule`, `MediaRule`, `Origin`, `StyleResolver`, `ComputedStyle`, `default_stylesheet`). `css.parse_stylesheet` returns a `StyleSheet`; `css.parser.parse_stylesheet` keeps returning the raw rule list. `values.py`, `properties.py` and `media.py` are public modules reached as `css.values`, `css.properties` and `css.media` (`Length`, `Percentage`, `Color`, `parse_length`, `parse_color`, `serialize_color`, `is_supported`, `parse_declaration`, `LONGHANDS`, `SHORTHANDS`, `MediaContext`, `MediaQueryList`, `parse_media_query_list`).

## Current state

- `css.selectors` exists (`src/fastenough/css/selectors.py`): type, universal, id, class and attribute selectors (all operators, `i`/`s` flags), all four combinators, selector lists, `:root`, `:first-child`, `:last-child`, `:only-child`, the `-of-type` variants, `:nth-child()`, `:nth-last-child()`, `:nth-of-type()`, `:nth-last-of-type()`, `:not()`, `:is()`, `:where()`, `:link`, `:any-link` (HTML `a` and `area` with an `href`), `:visited` (never matches: there is no history) and `:heading` / `:heading(...)`, and specificity. Anything else raises `SelectorError` instead of silently matching nothing. `:heading` matches HTML `h1` to `h6`; the level is the tag name's digit, and the HTML `headingoffset` attribute is ignored for now (documented in the module docstring). The functional form takes a comma-separated list of integer levels, as Selectors 5 defines. `compile()` is cached. Type selectors and attribute names are case-insensitive for HTML elements and case-sensitive for foreign elements, read through the optional `namespace_uri` protocol property (ADR 0011); namespace prefixes raise `SelectorError`. `ComplexSelector.rightmost_keys()` exposes the id, classes and type name of the rightmost compound for the cascade's rule index. `dom` uses the engine for its query methods. Tests run it against a fake element class, which keeps it independent of `dom`.
- `css/tokenizer.py` (roadmap step 1): a pure Python CSS Syntax Level 3 tokenizer following the Editor's Draft, standard library only. `tokenize(text, *, unicode_ranges_allowed=False)` preprocesses code points (CRLF/CR/FF to LF, NULL and surrogates to U+FFFD) and returns a flat list of tokens. There is one class per token type with `__slots__`: `IdentToken`, `FunctionToken`, `AtKeywordToken`, `HashToken` (`value`, `is_id`), `StringToken`, `BadStringToken`, `URLToken`, `BadURLToken`, `DelimToken`, `NumberToken`, `PercentageToken`, `DimensionToken` (`value`, `is_integer`, `unit`), `UnicodeRangeToken` (`start`, `end`), `WhitespaceToken`, `CDOToken`, `CDCToken`, the three punctuation tokens and the six bracket tokens. Every token keeps `source_text`, the exact slice of the preprocessed input it was consumed from, so concatenating tokens reproduces comment-free input. Only the three numeric tokens also keep `representation` with the spec's meaning, the number part as written (`5%` has `representation` `"5"` and `source_text` `"5%"`). Comments are consumed and dropped, as in the spec. Tokenizer-level parse errors that the suite represents as nodes (unterminated string or URL at EOF) are returned as `ParseError` nodes right after the token. The tokenizer loops advance the position on every iteration and never recurse, so it is linear and safe on adversarial input.
- `css/parser.py` (roadmap step 1): the parser entry points and `consume` algorithms, including all block, function, rule and declaration recovery. Component values are tokens, `SimpleBlock` (`type` is `"{}"`, `"[]"` or `"()"`, plus `content` and `closed`) and `Function` (`name`, `arguments`, `closed`). `source_text(component_values)` serializes a list of component values back to CSS text, recursing into blocks and functions and omitting a closing bracket when the input ended first; the round trip holds for comment-free input. Rules are `QualifiedRule(prelude, content)`, `AtRule(name, prelude, content)` (`content` is `None` for statement at-rules) and `Declaration(name, value, important)`. A rule's `content` is the raw list of component values between its braces, not a parsed declaration list: `parse_block_contents(content)` turns it into declarations and nested rules, and a block's token extent is the same either way, so the cascade can interpret nested rules when it needs them. `ParseError(kind)` nodes appear in result lists where the draft drops an invalid construct (`"invalid"`), and single-item entry points return `ParseError("empty" | "invalid" | "extra-input")` instead of raising. Nested blocks and functions use an explicit stack, so 100,000 levels of nesting parse without `RecursionError`. Entry points: `parse_stylesheet`, `parse_stylesheet_contents`, `parse_rule_list`, `parse_rule`, `parse_declaration`, `parse_declaration_list`, `parse_block_contents`, `parse_component_value`, `parse_component_value_list`, `parse_comma_separated_component_values` and `parse_unicode_range_descriptor`; each accepts a string, a token stream or a list of tokens/component values, and each is named after the draft's algorithm.
- The parser implements the current Editor's Draft (2026), not the 2021 Candidate Recommendation the suite was written against. The differences that show up in conformance are "parse a list of declarations" dropping at-rules, unicode-range tokens being opt-in, declaration value whitespace being discarded (and a declaration's terminating semicolon ending "parse a declaration"); the expected-failures file groups each case by cause.
- Conformance against [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) (commit `203ce36b`): 125 of 177 run cases pass, 52 are expected failures. Per file: `component_value_list` 38/50, `one_component_value` 9/10, `declaration_list` 7/10, `one_declaration` 13/21, `blocks_contents` 13/13, `rule_list` 15/15, `one_rule` 14/14, `stylesheet` 16/16, `stylesheet_bytes` 0/28 (deferred). The expected failures are grouped in `tests/css/conformance/expected_failures.txt`: optional unicode ranges (9), selector match operators that are not CSS Syntax tokens (2), unmatched closing tokens kept as component values (2), at-rules dropped by "parse a list of declarations" (3), declaration whitespace and semicolon handling (8), and byte stream decoding (28).
- `css/stylesheet.py` and `css/cascade.py` (roadmap steps 3a, 3b and 4a, exported from `fastenough.css`): `Origin`, `StyleSheet`, `StyleRule`, `MediaRule`, `parse_stylesheet` (compiles selectors and drops invalid rules, counted in `dropped_rules`; `@media` rules with a block become `MediaRule` objects with compiled children, other at-rules stay raw, and nested rules inside a declaration block are ignored), and `default_stylesheet()`, which loads `html.css` as a cached `USER_AGENT` sheet. A `StyleRule` keeps its raw `declarations` exactly as parsed (serialization and the critical CSS tool need them) and also holds `longhands`: the validated, expanded `LonghandDeclaration` objects (name, specified value, `!important`, source position) that the cascade uses. Every `StyleRule` and `MediaRule` has a `source_order` that increases in document order (pre-order) across the whole sheet, so rules inside `@media` sort correctly against later top-level rules; `index` stays the position in the containing rule list, and `parent_rule` walks the enclosing `@media` chain for serialization. `StyleSheet.style_rules()` iterates every style rule in document order, inside `@media` or not. `StyleResolver(user_agent=default_stylesheet(), user=(), author=(), viewport=None, media=None)` implements origins and importance, the `style` attribute, specificity and source order. `media` is a `MediaContext` and the single source of truth for the viewport; `viewport` is kept as a shortcut, supplying both is allowed only when they agree, and media queries are evaluated once while the sheets are indexed (a different viewport or media type needs a new resolver). `cascaded_values(element)` applies the property table and returns the winning longhand per property, so a later `margin: 0` beats an earlier `margin-top: 5px`. `matched_rules(element)` returns every matched rule lowest-precedence first, with the inline style as a last pseudo-entry. `computed_style(element)` returns a `ComputedStyle` (a read-only `Mapping` of every supported longhand plus custom properties): inheritance and CSS-wide defaulting are applied, lengths compute to pixels, percentages stay `Percentage`, and display is blockified. Computed styles and matches are cached by element identity. The resolver walks up to the nearest cached ancestor and computes the chain iteratively, so deep trees do not recurse.
- `css/media.py` (roadmap step 4a, public): `MediaContext`, the immutable description of a device and viewport (media type, width and height in CSS px, resolution in dppx, color and monochrome bits, grid, scripting, hover, pointer, update and the two user preferences), and `parse_media_query_list(source)` for a string or component values, returning a `MediaQueryList` with `matches(context)` and a normalized `str()`. It implements the Media Queries 4 grammar and the Media Queries 5 `scripting` feature, three-valued evaluation (unknown for `<general-enclosed>` and unknown features; `not unknown` stays unknown; unknown counts as false at the top level), per-query error recovery (`not all` for the bad entry only), the `min-`/`max-` prefixes, and both range syntax directions. Features: `width`, `height`, `aspect-ratio`, `orientation`, `resolution` (including `infinite`), `color`, `color-index`, `monochrome`, `grid`, `hover`, `any-hover`, `pointer`, `any-pointer`, `update`, `scripting`, `prefers-color-scheme`, `prefers-reduced-motion`, and the deprecated `device-*` features treated as the viewport. Lengths resolve `em`/`rem` against the initial 16px, `ex`/`ch` as 8px, viewport units against the context, reusing the unit factors from `properties.py`. `MediaContext.scripting` defaults to `"none"` and `prefers-color-scheme` to `"light"`, matching the missing JavaScript engine and the light-scheme system colors.
- `css/values.py` (roadmap step 3b, public): `Length(value, unit)`, `Percentage(value)` and `Color(r, g, b, alpha)` as frozen dataclasses; `parse_length`, `parse_length_percentage`, `parse_number`, `parse_color` and `serialize_color`. Length units are the absolute (`px`, `cm`, `mm`, `q`, `in`, `pt`, `pc`), font-relative (`em`, `rem`, `ex`, `ch`) and viewport (`vw`, `vh`, `vmin`, `vmax`) units, ASCII case-insensitive, with unitless zero accepted. Colors cover the 148 named colors from CSS Color 4 section 6.1, `transparent`, 3/4/6/8-digit hex, `rgb()`/`rgba()` and `hsl()`/`hsla()` in both legacy comma and modern space syntax (including `none`), and `currentcolor` as a marker string. `Color` channels and alpha are always floats, including named and system colors. Numeric token values are clamped to the finite float range in the tokenizer, and `_hsl_to_rgb` guards against a non-finite hue, so huge literals cannot produce `inf` or `nan`; `representation` and `source_text` keep the literal as written. System colors are fixed light-scheme values (our choice, there is no theme support): `Canvas` white, `CanvasText` black, `LinkText` `#0000ee`, `VisitedText` `#551a8b`, `ButtonFace`/`ThreeDFace` `#f0f0f0`, and so on. `serialize_color` implements the CSSOM sRGB serialization. The color suite passes 100%: `color_keywords_3` 160, `color_hexadecimal_3` 81, `color_hsl_3` 256, `color_keywords_4` 1, `color_hexadecimal_4` 324, `color_hsl_4` 500 cases, with no expected failures. The `lab`, `lch`, `oklab`, `oklch`, `hwb`, `color()` and Color 5 files are out of scope and not run.
- `css/properties.py` (roadmap step 3b, public): the longhand table (60 properties: box, sizes and offsets, margins and padding, the four border sides' width/style/color, `color` and `background-color`, fonts and text, lists and tables) plus the shorthands `margin`, `padding`, `inset`, `border-width`, `border-style`, `border-color`, `border`, `border-{top,right,bottom,left}`, `overflow`, `list-style`, `text-decoration` and a single-color `background`. `is_supported(name)` answers whether a name is in the table; `parse_declaration(name, value)` validates one declaration and expands it to longhands, returning `None` for invalid input. CSS-wide keywords are accepted for every property and shorthand. Value grammars are limited to what block and inline layout needs (documented in the module): the single-keyword `display` values, `auto`/`<length-percentage>`/`min-content`/`max-content`/`fit-content` for sizes, the listed keyword sets for the other properties, and negative values rejected where the spec forbids them. `background` only accepts one `<color>` for now. Custom properties keep raw component values; a normal declaration containing `var()` is invalid until substitution exists. `revert` is accepted but treated as `unset`. Computed numbers go through `clamp_number`, so `em` chains, absolute-unit factors and `larger`/`smaller` cannot overflow into `inf` or `nan`. The UA sheet has 226 declarations; 19 are dropped, all unsupported properties (`align-content`, `appearance`, `contain`, `contain-intrinsic-size`, `content-visibility`, `counter-increment`, `counter-reset`, `cursor`, `display-outside`, `justify-self`, `object-fit`, `overflow-clip-margin`, `text-shadow`), pinned by a test.
- Computed values resolve `em` against the element's own font size (the parent's in `font-size`), `rem` against the root font size, `ex` and `ch` as half an em (no font metrics yet), and viewport units against the resolver's `viewport`. `medium` is 16px, absolute-size keywords use the CSS Fonts 4 mapping, `larger`/`smaller` use a 1.2 ratio, and `bolder`/`lighter` follow the spec's relative-weight table. `line-height: normal` and numbers stay as they are; lengths and percentages compute to pixels. `currentcolor` in `color` inherits and in other properties computes to the element's `color` (a simplification: CSS keeps it until used-value time). Border widths compute to 0 when the matching style is `none` or `hidden`, and `thin`/`medium`/`thick` are 1/3/5 px. Blockification applies when `float` is not `none`, `position` is `absolute`/`fixed`, or the element is the root.
- The user-agent stylesheet (`src/fastenough/css/data/default_css/html.css`) is derived from section 15 (Rendering) of the HTML Standard, with its copyright and the full BSD 3-Clause license text in the header. It uses physical properties for horizontal-tb left-to-right text, omits quirks-mode-only rules, and splits selector lists so the supported part survives; rules with only unsupported selectors stay in the file for later. It adds the browser-default `body { margin: 8px; }` (the spec derives it from presentational hints, which are not supported yet) and documents that deviation. It parses with no top-level `ParseError`, compiles to 136 top-level style rules plus the one style rule inside `@media (scripting)` (137 through `style_rules()`), and 11 rules are dropped for unsupported selectors; tests pin both counts. `@media` is now a `MediaRule`; the `(scripting)` block stays in the file and does not apply because the default context has scripting off.
- Benchmarks (`tools/bench_css.py`, `tools/bench_cascade.py`, best of 5, development machine): tokenizing the 1 MB synthetic stylesheet takes 0.49 s and `parse_stylesheet` 0.69 s; tokenizing 1 MB of the shipped user-agent stylesheet takes 0.47 s and parsing it 0.76 s. On the 1 MB synthetic page (40,601 elements) against a 1,000-rule author stylesheet, cascading all elements takes 3.9 s and computing every computed style takes 6.2 s. Absolute times depend on the machine. The scaling tests compare N with 4N, for flat and nested element trees and for rules that cannot match; there is no budget yet.

## Testing

- `tests/css/conformance/test_syntax.py` runs the vendored [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite: one parametrized case per upstream (input, expected) pair, with ids such as `stylesheet-3` (file stem plus pair index). `to_json.py` next to it converts parsed objects to the suite's JSON representation. Cases we do not pass are in `expected_failures.txt`, grouped by cause and marked `xfail(strict=True)`. Run the suite with `pytest -m conformance`, or one case with `pytest "tests/css/conformance/test_syntax.py::test_syntax[stylesheet-3]"`.
- `tests/css/test_tokenizer.py` and `tests/css/test_parser.py` cover what the suite does not: CRLF/CR/FF and NULL/surrogate preprocessing, escapes at end of input, quoted and bad URLs, number representations, `source_text` round trips (including randomized comment-free input and unclosed blocks/functions at EOF), unicode ranges with and without the tokenizer flag, `!important` with whitespace and comments, nested rules through `parse_block_contents`, `ParseError` placement, 100,000-deep nesting, a randomized no-input-raises test, and N versus 4N scaling with best-of-N timings.
- `tests/css/test_stylesheet.py` and `tests/css/test_cascade.py` cover the stylesheet object and every cascade rule: origin and importance order, inline styles versus id/important rules, specificity of the matching complex selector in a list, source order across and within sheets, duplicate declarations, dropped selectors, custom property case, the matched-rules pseudo-entry, and the rule index checked against brute-force matching (including SVG name case). They use a fake element class; a few integration tests parse real HTML with `dom`. `tests/css/test_stylesheet.py` also covers `MediaRule`, nested media, `source_order`, `parent_rule`, `style_rules()`, dropped rules inside media and 10,000-deep nesting. `tests/css/test_cascade_media.py` covers media-aware indexing, source order across media blocks, `MediaContext`, the `viewport`/`media` agreement check, the matched-rule media chain, and the UA sheet's `noscript` rule with scripting on and off.
- `tests/css/test_media.py` covers the media query grammar and evaluation: types, case, per-query error recovery, ranges, relative and viewport lengths, prefixes, unknown terms and three-valued logic, every supported feature, nested conditions and serialization. `tests/css/test_finite_numbers.py` covers the finite-number clamp in the tokenizer and in computed values, including a 400-digit `font-size`, `hsl()` with a huge hue, and float `Color` channels.
- `tests/css/test_values.py` covers length units, `parse_length_percentage`, numbers, named/system/hex/rgb/hsl colors, invalid colors, `currentcolor` and `serialize_color`. `tests/css/test_properties.py` has a valid and an invalid case for every longhand, shorthand expansion (including the 1-to-4 box forms), CSS-wide keywords, `var()` rejection, shorthand-versus-longhand cascade order, and the UA sheet's dropped-declaration count and names. `tests/css/test_computed_style.py` covers inheritance, defaulting, `em`/`rem` chains, percentages, line-height, viewport units, `currentcolor`, system colors, relative weights, blockification, border widths, custom properties, caching and a 100,000-deep tree.
- `tests/css/conformance/test_color.py` runs the sRGB `color_*.json` files (1,322 cases). It uses the same id scheme and expected-failures mechanism as `test_syntax.py`, with `color_expected_failures.txt` (currently empty). Those suites are marked `conformance`; run them with `pytest -m conformance`.
- `tests/css/test_default_stylesheet.py` pins the spec-derived user-agent sheet's parse, compiled and dropped rule counts and checks display, heading, body-margin and link colors through computed styles. `tests/css/test_cascade_scaling.py` checks N versus 4N elements (flat and nested) and N versus 4N non-matching rules.
- The vendored data is in `tests/data/css-parsing-tests/`; its `SOURCE` records the upstream commit. `An+B.json` belongs to the selector engine, and the non-sRGB `color_*.json` files (lab, lch, oklab, oklch, hwb, color(), Color 5) are vendored but not run.

## Roadmap

1. ~~Tokenizer and parser, tested against the [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite.~~ Done (`css/tokenizer.py` and `css/parser.py`, 125 of 177 run cases pass, 52 grouped expected failures, deep nesting and linear-time scaling tests, `tools/bench_css.py`).
   Deferred from this step: byte stream decoding (`stylesheet_bytes.json`), which needs the WHATWG Encoding label table and the `@charset` sniffing rules; it belongs with the stylesheet loader in step 3.
2. ~~Selector engine, then switch `dom` from `cssselect` to it.~~ Done. Remaining: dynamic pseudo-classes (`:hover`, `:focus`, form states) through optional protocol methods, `:empty`, `:has()`, namespace prefixes in selectors, `:nth-child(An+B of S)`.
3. Cascade and computed values for the properties needed by block and inline layout.
   3a. ~~Token `source_text`, `parser.source_text`, a spec-derived user-agent sheet, the stylesheet object, the cascade, matched rules and the rule index.~~ Done (`css/stylesheet.py`, `css/cascade.py`, `tools/bench_cascade.py`).
   3b. ~~The property table; inheritance and CSS-wide defaulting; value parsing for the supported properties; computed values for display, box model, colors, fonts, sizes and position; the `color_*.json` conformance files; `:heading`; the body margin; the full BSD 3-Clause text.~~ Done (`css/values.py`, `css/properties.py`, `ComputedStyle`, `tests/css/conformance/test_color.py`). Computed styles stay in the resolver; the renderer asks the resolver for them.
4. Media queries, then the rest of the cascade refinements.
   4a. ~~`@media` parsing and evaluation (`css/media.py`), `MediaRule`, document-order `source_order`, `parent_rule`, `StyleSheet.style_rules()`, media-aware indexing, the finite-number clamp carried over from 3b, and the UA sheet pins.~~ Done (`css/media.py`, `MediaRule`, `tests/css/test_media.py`, `tests/css/test_cascade_media.py`).
   4b. `var()` substitution, real `revert`, and `@supports`. Later: more properties as `renderer` needs them.

## Consumers outside the browser

The planned sibling projects in [../architecture.md](../architecture.md#planned-sibling-projects) put requirements on this module beyond what the renderer needs. The above-the-fold CSS generator needs the cascade to report which rules matched an element (with each rule's stylesheet and source position), which `StyleResolver.matched_rules` provides, and needs rules to serialize back to CSS text inside their wrapping at-rules, for which tokens keep their exact `source_text`. An HTML sanitizer or an email CSS inliner can use the public value level without the cascade: `css.properties.parse_declaration` answers "is this declaration valid?" and returns its longhands, and `css.values` parses and serializes lengths and colors. The HTML to PDF generator needs print media and CSS Paged Media (`@page`, page break properties).

## Open questions

- How to handle incremental style invalidation when the DOM mutates (start with recomputing everything, then add invalidation by selector features). The cascade caches matches and computed styles per element by identity, so a mutation currently needs a new `StyleResolver`.
- `dom.Element.computed_style` is an empty dict placeholder from an older design. `dom` may not import `css.cascade` (ADR 0003), and computed styles are now owned by `StyleResolver`, so the placeholder should probably be removed; the renderer will ask the resolver.
- `:heading` ignores HTML's `headingoffset` attribute, so `:heading(3)` does not see a shifted level. Support needs the document language's heading level, which the selector engine cannot get from the current element protocol.
- Font metrics: `ex` and `ch` are approximated as half an em until the renderer can measure fonts. `currentcolor` is resolved at computed-value time rather than used-value time. Both are documented in `properties.py`.
- `revert` is treated as `unset`; real reverting needs cascade origins to be re-run without the winning declaration. `var()` substitution needs custom-property storage and dependency cycles.
- Nested style rules: `parse_block_contents` returns them, but the stylesheet model ignores them in 3a. The cascade needs a nested-rule representation and the `&` selector before they can take part.
- Media queries cover the features listed in the `css/media.py` bullet; `color-gamut`, `scan`, `overflow-block`, `prefers-contrast` and other Media Queries 4/5 features are unknown and therefore do not match. The context is fixed for the resolver's lifetime, so a viewport or preference change needs a new resolver. `parse_media_query_list` is not yet wired to `<link media>` or `<style media>` in `dom`; that needs the element protocol to expose the attribute and belongs to a later step. Nested `@media` blocks are walked iteratively, but nested parentheses inside one media condition are still parsed by recursive descent, so pathological nesting (thousands of levels) can hit Python's recursion limit.
- Quirks-mode-only rules are omitted from the user-agent sheet because the cascade has no document mode yet. When `Document.mode` is available, the spec's quirks sections can be added back.
- `css/selectors.py` has its own small scanner for selectors. It was left untouched in step 1; a follow-up can rebuild it on `css.tokenizer` (and then support escapes uniformly), after the selector engine's Level 4 work.
- Custom property values keep their component values; their original text is not stored. `parse_unicode_range_descriptor` exists for the descriptor consumer, but "consume a declaration" does not automatically re-tokenize `unicode-range` values, because descriptor interpretation is a later step.
