# 0024. Gradients, shadows and text clips stay semantic in the display list

- Status: Accepted
- Date: 2026-12-17

## Context

Step 6d-2b paints gradients, `box-shadow`, `text-shadow` and `background-clip: text`. The display list is also read by consumers other than the raster backend ([ADR 0006](0006-renderer-display-list-and-output-backends.md)): a PDF writer has shadings of its own and can blur, and pixels made in `paint` would take both from it. [ADR 0023](0023-semantic-borders-radii-and-outlines-in-the-display-list.md) kept borders semantic for the same reason.

## Decision

1. A gradient is a `Gradient`: its kind, its geometry in the coordinates of its tile, the fixed up stops (offsets as fractions, colour channels in the interpolation space; a transition hint is cut into stops, as Chrome does, since step 6d-2c), the space, the hue method and whether it repeats. Keywords, angles, lengths, stop fixup and degenerate shapes are resolved in `paint`, once.
2. It is drawn by its own command, `DrawGradient`, with the tiling fields of `DrawTiledImage`. A paint on `FillRect` could not express `background-size` and `background-repeat`, and a gradient as the `image` of `DrawTiledImage` would hand consumers an object without `width`, `height` or pixels. A new command makes a consumer that does not know it fail with `TypeError`, as the others do.
3. A box shadow is a `DrawShadow`: the box it belongs to (the border box, or the padding box of an `inset` one) with its radii, the offset, blur, spread, colour and `inset` flag. One command per shadow, painted last to first.
4. A text shadow is a `TextShadow` on `DrawText.shadows` and `DrawLine.shadows`, so it stays with what casts it.
5. `background-clip: text` is `DrawTextClip(content, mask)`: the background commands and the text and lines that clip them, together in one command. A push and pop of a text clip would have to hold for any commands between them, which needs a clip stack of masks in every backend; that belongs with layers (6d-2c). A PDF writer uses the mask as a text clipping path around the content.
6. The raster backend computes gradient pixels and blurred coverage (`backends/_gradients.py`, `_shadows.py`, `_effects.py`). `TextBackend` ignores all of it, except that transparent text on a background clipped to it takes a colour from the background.

## Consequences

- Three new command classes and two new fields. A consumer of the display list must handle `DrawGradient`, `DrawShadow` and `DrawTextClip`.
- The text of a clipped background is in the list twice: in the mask, and as the text painted on top.
- A group blend of several clipped layers is per command, which is exact for the binary coverage of the bitmap font and will need care with anti-aliased glyphs (6g).
