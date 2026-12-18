# 0026. Transforms are matrices in the display list

- Status: Accepted
- Date: 2026-12-18

## Context

Step 6d-2c-2 draws 2D transforms. `transform`, `translate`, `rotate` and `scale` change where and in what shape a stacking context is painted, never the layout. The display list is read by more than the raster backend ([ADR 0006](0006-renderer-display-list-and-output-backends.md)): a PDF writer maps a transform to its `cm` operator. This is a new record, not an extension of [ADR 0025](0025-clips-with-radii-and-opacity-groups-in-the-display-list.md), because a transform changes the coordinate system of commands, which clips and groups do not, and every consumer has to know that.

## Decision

1. `PushTransform(matrix)` and `PopTransform` bracket the commands of one transformed stacking context. `matrix` is a `vector.Transform`. Coordinates of the commands inside, clips and nested transforms included, are those of the untransformed page; consumers compose the matrices.
2. The pair is nested inside the `PushGroup` of the same context, and clips of ancestors stay outside it, so they are not transformed.
3. The list does not say how the pixels are made. The raster backend (`backends/_transform.py`) rewrites the list before drawing: under a whole-pixel move or an axis-aligned positive scale it maps the coordinates of each command, so edges stay sharp and nothing is resampled; otherwise it draws the content into a layer at the scale of the matrix and resamples it with bilinear sampling.
4. `TextBackend` paints from the box tree and only moves a transformed box by the distance the matrix moves the centre of its border box, snapped to cells.

## Alternatives

- **Transform every command in the backend.** Rotated gradients, shadows, tiled images, borders and bitmap glyphs would each need a second implementation. A layer draws each of them as it already does.
- **Always resample a layer.** A box at `scale(4)` would be blurred, where Chrome draws it sharp, and a moved box would cost a layer and lose exactness.
- **Bake transforms into the commands in `paint.py`.** The list would stop being semantic, and a rotated box has no command to become.

## Consequences

- Every consumer of the display list must handle the two commands.
- Rotated text is resampled bitmap text. Text under a scale is resampled from the bitmap font at that scale, where Chrome draws outlines.
- Fractional edges of mapped (scaled) boxes are snapped to pixels; Chrome anti-aliases them.
- Resampled layers are limited by `TRANSFORM_BUDGET` pixels in one draw; content past it is left out.
