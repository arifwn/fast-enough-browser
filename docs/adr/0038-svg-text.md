# 0038. SVG text

- Status: Accepted
- Date: 2026-12-24

## Context

Step 6i-2 draws SVG `<text>` and `<tspan>`, which the earlier SVG steps
([ADR 0029](0029-inline-svg-painting.md),
[ADR 0032](0032-svg-documents-as-images.md),
[ADR 0034](0034-svg-gradients-clip-paths-and-opacity.md)) left out. SVG
positions text by character (`x`, `y`, `dx`, `dy` and `rotate` lists, text
chunks, `textLength`), which HTML line layout cannot express, and paints it
with the same fills, strokes, gradients, clips and transforms as shapes.

## Decision

1. **A separate layout pass.** `renderer/svg/_text.py` turns a `<text>` subtree
   into positioned glyphs. It measures through the page's text measurer, passed
   into `paint_svg`, so `Page(fonts=...)` uses matched faces and a page without
   it uses the bitmap font, as HTML text does. No module boundary changes.

2. **Glyphs are filled as outlines (`DrawPath`), not `DrawText`.** A glyph that
   is rotated, stretched by `lengthAdjust="spacingAndGlyphs"`, stroked or
   filled with a gradient needs its outline. Ten comparison pages against
   Chrome 158, drawn both ways, gave these mean/maximum channel differences:

   | page | outlines | `DrawText` under a transform |
   |---|---|---|
   | solid fill | 0.36/154 | 0.61/163 |
   | nested `tspan` | 0.91/255 | 1.05/255 |
   | `x`/`y` lists | 0.13/133 | 0.13/133 |
   | font families | 1.37/239 | 1.68/239 |
   | letter and word spacing | 0.58/171 | 0.73/167 |
   | `rotate` list | 0.05/32 | 0.18/89 |
   | `rotate` repeating | 0.09/94 | 0.24/116 |
   | SVG transforms | 0.28/137 | 0.66/157 |
   | `spacingAndGlyphs` | 2.66/255 | 3.09/255 |
   | nested `viewBox` | 0.54/167 | 3.29/203 |

   Outlines also keep one path through the backend for every paint, so text
   needs no new display list command. The bitmap font's glyphs become paths of
   unit rectangles (cached, at most 4,096). Only a caller's own `TextMeasurer`,
   which has no outlines, falls back to `DrawText`, for solid fills only.

3. **Layout rules**, checked against Chrome 158. On 40 pages, 554 of 567
   character positions were compared and all agree within 0.48px; the other 13
   are in `<text>` inside `<clipPath>` or `<defs>`, which the harness skips.

   - White space collapses across `<tspan>` boundaries, leading and trailing
     spaces are removed, and `white-space: pre` keeps spaces and turns newlines
     and tabs into spaces. `xml:space` is a presentational hint for
     `white-space`, so CSS wins over it.
   - `x`, `y`, `dx`, `dy` and `rotate` give one value per code point of the
     element's subtree, and the innermost list wins. The last `rotate` value
     repeats to the end of its element. A combining mark uses up its list
     entry and stays with its base.
   - A character with an explicit `x` or `y` starts a text chunk.
     `text-anchor` comes from the first character of the chunk.
   - `textLength` is applied from the innermost element out.
     `lengthAdjust="spacing"` spreads the difference over the gaps between
     characters, `spacingAndGlyphs` scales positions and glyphs. With
     `spacing`, a descendant that has its own `textLength` counts as one
     character of its ancestor, and text after a span moves by one gap more
     than the span grew, both as Chrome does. Nesting with
     `spacingAndGlyphs` was not measured.
   - Kerning applies inside one face and is reset by a new chunk, `dx` or `dy`.
   - `dominant-baseline` and `alignment-baseline` shift by half the x-height
     (`middle`), half of ascent minus descent (`central`), 0.8 ascent
     (`hanging`), 0.5 ascent (`mathematical`), the descent (`ideographic`,
     `text-after-edge`) or the ascent (`text-before-edge`). Chrome does nothing
     for `text-top` and `text-bottom`, and neither do we. `css` rejects
     `text-before-edge` and `text-after-edge` for `alignment-baseline`, though
     Chrome shifts for them.
   - `baseline-shift` accumulates down the tree.
   - `getStartPositionOfChar` in Chrome includes `baseline-shift` and
     `alignment-baseline` but never `dominant-baseline`. There is no such API
     here, but comparisons have to allow for it.
   - The bounding box of a `<text>` (for `objectBoundingBox` units) is the
     union of each character's advance by ascent plus descent, rotated.

4. **Painting.** `paint-order` runs its stages over each run of characters
   that shares groups, clips and order. `<tspan>` `opacity` and `clip-path`
   open a group or clip around its characters. Strokes (with dashes and
   `non-scaling-stroke`) are built in the text's user space, and gradients
   keep the whole `<text>` box. `<text>` inside `<clipPath>` contributes its
   glyph outlines with each character's `clip-rule`; hidden text contributes
   nothing.

5. **SVG files as images.** The `ImageDecoder` protocol
   ([ADR 0019](0019-replaceable-components-and-image-decoders.md)) is not
   involved: `Page` gives its own measurer to `parse_svg_document`, which keeps
   it on the `SvgImage`. Without `fonts=` an SVG image uses the bitmap font.
   With `fonts=` it uses the page's fonts, plus its own `@font-face` rules with
   `data:` sources. The page's web fonts do not reach it.

6. **Bounds.** One paint pass lays a `<text>` out once for clipping and
   bounding boxes. `rotate` lists are resolved in linear time. `textLength`
   may visit `max(1,000,000, 8 × characters)` glyphs per `<text>`; elements
   past that keep their natural length. Layout reports progress and can be
   cancelled ([ADR 0020](0020-progress-reports-and-cancellation.md)).

## Consequences

- Logos, badges, buttons and chart labels made of SVG text now draw.
  `TextBackend` still shows an inline SVG as `[name]`.
- Every glyph is one `DrawPath`, so 100,000 characters are 100,000 commands.
- We do not hint. Chrome snaps glyph edges to pixel rows, which accounts for
  much of the pixel difference left. Dashes on glyph outlines also fall in
  other places than Chrome's; why was not found.
- Not done: `<textPath>`, `writing-mode` in SVG, bidirectional reordering,
  shaping, `<a>` inside text (its characters are dropped), text selection and
  `font-variant`.
