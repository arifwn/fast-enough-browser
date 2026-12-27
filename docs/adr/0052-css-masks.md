# 0052. CSS masks

- Status: Accepted
- Date: 2026-12-27

## Context

`css` computed every `mask-*` property and the renderer painted none, so every icon drawn as a background colour under a `mask-image` (Wikipedia, GitHub and Google use this) was a solid square. A mask applies to a whole stacking context, like `opacity`, and its layers are placed like background layers. The display list is read by consumers other than the raster backend ([ADR 0006](0006-renderer-display-list-and-output-backends.md)), and must draw the same under any clip, at any page scale, moved by a scroll ([ADR 0050](0050-fixed-and-sticky-while-scrolling.md)) and inside transforms.

## Decision

1. Two commands, `PushMask(layers)` and `PopMask`, bracket the masked stacking context.
2. A `MaskLayer` holds the tile command that would draw the layer as a background (`DrawTiledImage` or `DrawGradient`, `None` for transparent black), its mode and its composite operator. Placement is resolved once in `paint`, by the code backgrounds use, and whatever maps commands (page scale, scroll, transforms) maps the layers with them. A PDF writer can write a soft mask from them.
3. Where a map cannot express a layer (a gradient under a non-uniform scale), the masked content is resampled with it, as such a gradient is.
4. The raster backend draws the content into a layer of its own, computes the coverage with the code that draws backgrounds, multiplies, and composites. A single plain fill skips the content layer. This is a choice of the backend, not of the display list.
5. A mask past the layer or mask budget is not applied, and its content is drawn as it is: an unreadable page is worse than an unmasked one, and a mask cannot be approximated by an alpha as a group's opacity can.
6. A layer with no usable image is transparent black, as Chrome 158 does, so a failed icon is not seen rather than a square.

## Consequences

- A consumer of the display list must handle `PushMask` and `PopMask`.
- Masked content costs a layer and the coverage of its box for each layer of the mask; small equal masks are computed once.
- `url(#id)` to an SVG `<mask>` and `mask-border` are not drawn (see the renderer module document for all gaps).
