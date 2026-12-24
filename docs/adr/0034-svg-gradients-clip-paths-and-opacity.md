# 0034. SVG gradients, clip paths, group opacity and fractional tiles

- Status: Accepted
- Date: 2026-12-24

## Context

Step 6i-1 adds SVG `<linearGradient>` and `<radialGradient>` fills and strokes,
`<clipPath>` and CSS `clip-path` basic shapes, group and nested-viewport
`opacity`, and Chrome-matching fractional `background-size` / `background-position`
tiling. The display list needs to carry gradient paints on arbitrary vector paths
and vector clip regions across both inline SVG and HTML elements without
breaking existing consumers, CSS transforms or memory limits
([ADR 0006](0006-renderer-display-list-and-output-backends.md),
[ADR 0024](0024-gradients-shadows-and-text-clips-in-the-display-list.md),
[ADR 0025](0025-clips-with-radii-and-opacity-groups-in-the-display-list.md),
[ADR 0029](0029-inline-svg-painting.md)).

## Decision

1. **Gradient fills and strokes on `DrawPath`.** Extend `DrawPath` with
   `gradient: PathGradient | None = None` rather than introducing a separate
   gradient-path command or flattening gradient fills to raster tiles during
   display-list construction. `PathGradient` reuses `GradientStop` and carries
   `kind` (`"linear"` or `"radial"`), `geometry` (gradient-space endpoints or
   two-point conical circles `(cx, cy, r, fx, fy, fr)`), `transform` (mapping
   gradient coordinates into the path's user space), `spread` (`"pad"`,
   `"reflect"` or `"repeat"`), `space` (`"srgb"` or `"srgb-linear"`) and
   `opacity`. This keeps `DrawPath` transforms, `non-scaling-stroke`,
   bounding-box accounting and `PushGroup` opacity uniform, while leaving box
   background `Gradient` / `DrawGradient` intact. Unlike CSS box gradients
   (premultiplied in CSS Images 4), SVG gradient stops interpolate channels
   unpremultiplied in `space` with linear alpha interpolation to match
   Chrome 158 and SVG 2.

2. **Vector clip paths via `PushPathClip` and `PopPathClip`.** Add
   `PushPathClip(paths: tuple[tuple[Path, Transform, str], ...])` and
   `PopPathClip()` as the vector clip pair alongside `PushClip` and
   `DrawTextClip` anticipated in ADR 0025. Child shapes and `<use>` targets of
   one `<clipPath>` union into a single `PushPathClip`'s `paths` tuple; chained
   `clip-path` references (or ancestor clips) emit nested `PushPathClip`
   commands for intersection. CSS `Transform` lowering maps both `PathGradient`
   and `PushPathClip` matrices when lowering 2D CSS transforms on SVG and HTML
   elements. `RasterBackend` saves the cropped backdrop under a bounded layer
   budget (`_MAX_CLIP_SAVE_BYTES`) and blends the unioned anti-aliased path
   coverage mask back on `PopPathClip`.

3. **Group opacity reuses `PushGroup` / `PopGroup`.** `<g>`, `<use>` and nested
   `<svg>` elements skip painting when `opacity <= 0` and emit `PushGroup` /
   `PopGroup` inside their viewport clip and outside their own `clip-path` when
   `0 < opacity < 1`.

4. **Fractional background tiles.** When any tile origin or size is fractional,
   `RasterBackend` evaluates repeats, `round` and `space` directly in floating
   point (rasterizing SVG backgrounds to `ceil(ftw) x ceil(fth)` and resampling
   gradients analytically with anti-aliasing at discontinuities) while keeping
   whole-pixel tiles on the existing integer fast path.

## Consequences

- Existing `DisplayList` consumers and `TextBackend` continue to handle all
  previous commands unchanged (`TextBackend` ignores `PushPathClip`/`PopPathClip`
  and paints paths/shapes only via SVG `[aria-label]`/`<title>` text rules).
- Multi-child `<clipPath>` union is evaluated per pixel as `max` mask coverage
  rather than geometric boolean union, leaving tiny anti-aliased seam attenuation
  when child paths touch exactly edge-to-edge.
- `<pattern>`, `<mask>` and `<filter>` remain deferred. SVG `<text>`, also
  inside `<clipPath>`, came with [ADR 0038](0038-svg-text.md).
