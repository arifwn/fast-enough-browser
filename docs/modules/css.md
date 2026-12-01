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

## Internal structure (planned)

```
fastenough/css/
  __init__.py
  tokenizer.py
  parser.py          stylesheet / rule / declaration parsing
  selectors/         parser, matcher, specificity
  values/            per-property value grammars and computed value types
  properties.py      property table: initial value, inherited flag, parser
  cascade.py         StyleResolver, rule indexing by id/class/tag for speed
  media.py
  data/default_css/html.css
```

## Current state

- `css.selectors` exists (`src/fastenough/css/selectors.py`): type, universal, id, class and attribute selectors (all operators, `i`/`s` flags), all four combinators, selector lists, `:root`, `:first-child`, `:last-child`, `:only-child`, the `-of-type` variants, `:nth-child()`, `:nth-last-child()`, `:nth-of-type()`, `:nth-last-of-type()`, `:not()`, `:is()`, `:where()`, and specificity. Anything else raises `SelectorError` instead of silently matching nothing. `compile()` is cached. Type selectors and attribute names are case-insensitive for HTML elements and case-sensitive for foreign elements, read through the optional `namespace_uri` protocol property (ADR 0011); namespace prefixes raise `SelectorError`. `dom` uses it for its query methods. Tests run it against a fake element class, which keeps it independent of `dom`.
- The user-agent stylesheet (`src/fastenough/css/data/default_css/html.css`, from WebKit/KHTML, LGPL header retained) is shipped but nothing parses it yet.

## Roadmap

1. Tokenizer and parser, tested against the [css-parsing-tests](https://github.com/SimonSapin/css-parsing-tests) suite.
2. ~~Selector engine, then switch `dom` from `cssselect` to it.~~ Done. Remaining: dynamic pseudo-classes (`:hover`, `:focus`, form states) through optional protocol methods, `:empty`, `:has()`, namespace prefixes in selectors, `:nth-child(An+B of S)`.
3. Cascade and computed values for the properties needed by block and inline layout: `display`, box model, `color`, `background-color`, font properties, `width`/`height`, `position` (static only at first).
4. `@media`, then more properties as `renderer` needs them.

## Open questions

- How to handle incremental style invalidation when the DOM mutates (start with recomputing everything, then add invalidation by selector features).
- Whether to keep the WebKit-derived UA stylesheet (LGPL) or write one from the HTML spec's rendering section. Licensing compatibility with GPLv3 is fine, but a spec-derived sheet may be easier to keep in sync.
