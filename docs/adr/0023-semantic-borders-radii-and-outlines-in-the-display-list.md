# 0023. Borders, rounded corners and outlines stay semantic in the display list

- Status: Accepted
- Date: 2026-12-16

## Context

Step 6d-2a paints every border style, `border-radius` and outlines. All of them can be expressed as `DrawPath` commands ([ADR 0022](0022-vector-paths-and-replaceable-path-rasterizer.md)), but a display list is also read by other consumers ([ADR 0006](0006-renderer-display-list-and-output-backends.md)): a PDF writer wants to know that something is a border or a rounded background, and a text backend has no use for paths. Images need their corners cut too, and the raster backend has no layers yet.

## Decision

1. `DrawBorder` and `FillRect` gain `radii`, a `geometry.Radii` (four `(horizontal, vertical)` pairs from the top left clockwise) or `None` for square corners. The radii are used values: percentages resolved and the overlap factor applied. `DrawTiledImage` gains `radii` as well, which rounds its `clip_rect`.
2. An outline is a `DrawBorder` whose rectangle is the outline's outer edge, so backends have no second code path. `paint` decides its place in the paint order and its geometry.
3. `DrawImage` gains `clip_rect` and `radii`: the image is drawn to `rect` and shows only inside the rounded `clip_rect`. A separate push and pop of a rounded clip was the alternative. It would have to hold for any commands in between, which needs a clip stack of masks or layers in every backend. That belongs with layers (step 6d-2c, where `overflow` clips children by the rounded box). One image with one mask needs neither, and a PDF writer can still write it as a clip path around one image.
4. The raster backend turns these into paths for its `PathRasterizer`, so a replacement draws borders too. Square borders that are solid in one colour are drawn as rectangles, as before, and never reach the rasterizer.
5. `dump()` writes `radii=` and `clip=` only when they are set, on the command's line, so dumps of square boxes are unchanged.

## Consequences

- No new command class, so consumers that accepted the old list still do. A consumer that ignores the new fields draws square corners.
- The rules for dashes, dots, shades and joins live in the raster backend (`backends/_borders.py`). A PDF writer will have to share or repeat them, as PDF has no CSS border styles.
- A rounded `overflow` clip is not expressible yet.
