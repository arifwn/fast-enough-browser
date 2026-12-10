# 0018. Presentational hints in the cascade

- Status: Accepted
- Date: 2026-12-10

## Context

HTML section 15 ("Rendering") maps presentational attributes to CSS: `bgcolor`, `width`, `height`, `cellpadding`, `cellspacing`, `border`, `<font color face size>`, `<body marginwidth>`, `<ol start>`, `<li value>`, `<img hspace>` and more. Until now none of them reached CSS. The user-agent sheet carried the hints a selector can express (`p[align=center]`, `td[valign]`, `table[rules]`), and the renderer read `<img width>`/`<img height>` itself as a stand-in, applied only when the computed size was `auto`. That stand-in got the cascade wrong (an author `width: auto` lost to the attribute), and everything else was missing. Old pages, and tables in particular, lay out mostly through these attributes, so the coming table layout work depends on them.

CSS Cascade 5 section 6.5 puts presentational hints in their own "author presentational hint origin", between the user origin and the author origin. For `revert` that origin counts as part of the author origin, and for `revert-layer` it does not.

## Decision

1. `css` computes presentational hints in the cascade, so every consumer of `StyleResolver` (renderer, serializers, sibling projects) sees them. The private `css/_hints.py` reads the element through the selector protocol, so `css` still does not import `dom`. It returns `(property, value)` pairs, already resolved for hints that depend on an ancestor (a cell's `cellpadding` and `border=0` come from its table).
2. Hints rank between user normal and author normal. Any author declaration of the property, rule or inline and `revert`/`revert-layer` included, beats a hint. A hint beats every non-important user and user-agent declaration, including user-agent logical declarations that map onto the hint's physical property. Important user and user-agent declarations beat it. A `revert-layer` that falls off the author origin lands on the user origin rather than on the hint. This is a documented simplification of section 6.5's rule for `revert-layer`.
3. The hint tuple is part of the cascade signature, so the sharing caches never give one element the style of an element with different presentational attributes. An element without hints keeps the old signature, and the hot path pays one set lookup on the element's local name.
4. The CSS-expressible hints stay in the user-agent sheet, in the user-agent origin. Moving them would change nothing visible, except that a hint rule there loses to a more specific user-agent rule. The attribute-value hints, which a selector cannot express, live in `_hints.py`. That includes undoing the sheet's `table[border] > tr > td` rule for `border=0`, which the Standard applies "only if border is not equivalent to zero".
5. The HTML microsyntax parsers that hints need (integers, non-negative integers, dimension values, nonzero dimension values, legacy color values) live in the new public `utils.microsyntax`, shared by `css` and `renderer`. They return plain numbers and tuples, so `utils` stays free of CSS types.
6. The renderer's `<img>` dimension stand-in is removed. List numbering reads the `list-item` counter's `counter-reset`/`counter-set`, which `<ol start>`, `<ol reversed>` and `<li value>` produce.

## Consequences

- Tables, fonts, body margins, image sizes and list numbering on legacy markup now cascade correctly, and an author rule always overrides an attribute.
- Behaviours that are not CSS declarations stay renderer work: "align descendants" for `<center>` and `<div align>`, and `<table align>` as a float.
- Not covered: the body's `link`/`vlink`/`alink` (they redefine system colors, which this engine keeps fixed), margins a frame passes to its document, and quirks-mode-only hints.
- `matched_rules` does not list hints, since they are not rules. `cascaded_values` and `computed_style` include them.
