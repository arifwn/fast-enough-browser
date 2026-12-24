# 0028. TrueType font parser, measurer and glyph drawing

- Status: Accepted
- Date: 2026-12-22

## Context

[ADR 0016](0016-renderer-bitmap-font-first.md) bundled the Spleen bitmap font first and decided (point 5) that a pure Python TrueType parser and anti-aliased rasterizer would plug in later as another `TextMeasurer` plus glyph source without changing layout or the display list. [ADR 0022](0022-vector-paths-and-replaceable-path-rasterizer.md) added vector `Path`s (keeping quadratics as quadratics for TrueType) and the replaceable `PathRasterizer`. [ADR 0019](0019-replaceable-components-and-image-decoders.md) requires slow pure Python components to be replaceable by the caller and never hide failures behind fallbacks.

Font matching, `@font-face` and web font fetching are step 6h. This step (6g) makes a single TrueType font usable end to end: opening a font file, measuring text in layout, and drawing anti-aliased glyphs in the raster backend.

## Decision

1. **The font object and parser (`renderer.fonts.truetype`).** `TrueTypeFont.from_bytes(data, index=0, *, progress=None)` (also `parse_truetype(...)`) parses `0x00010000` / `true` sfnt containers and `ttcf` collections using only the standard library. It reads `head`, `hhea`, `maxp`, `hmtx`, `loca` (short and long), `glyf` (simple and composite glyphs, flattened to `renderer.vector.Path` in font units with quadratics kept), `cmap` (formats 0, 4, 6 and 12, preferring a Unicode full-repertoire subtable), `OS/2`, `name`, `post` and `kern` format 0, and reads past `GPOS`/`GSUB`/hinting/variable tables. Malformed inputs raise `FontError` (a `ValueError`); bounds, cycle detection, composite depth (`MAX_COMPOSITE_DEPTH = 32`), component count (`MAX_COMPOSITE_COMPONENTS = 4096`) and point count (`MAX_GLYPH_POINTS = 100_000`) are enforced, and glyph parsing is lazy and cached per glyph ID. CFF (`OTTO`) outlines, rejected at first, are read since [ADR 0037](0037-cff-outlines.md).

2. **The measurer.** `TrueTypeMeasurer(font)` implements `TextMeasurer` (`measure_width`, `line_height`, `space_width`, `font_metrics`, `snap_inline`, `snap_block`). It computes vertical metrics from `OS/2` typo metrics when `USE_TYPO_METRICS` is set and otherwise from `hhea` (as Chrome does on Linux), adds `kern` format 0 pair kerning, falls back to glyph 0 (`.notdef`) for unmapped code points, and keeps identity snapping like `BitmapFontMeasurer`. Callers pass `Page(doc, measurer=TrueTypeMeasurer(font))`.

3. **How `DrawText` finds its glyph source.** `DrawText` keeps its existing `font: FontSpec` field without changing the display list commands. When `paint` asks a measurer that supplies `font_spec(style)` (such as `TrueTypeMeasurer`), `FontSpec.key` identifies the font (for `TrueTypeFont`, `"truetype:<sha256[:16]>@<index>"`). When `RasterBackend` draws a `DrawText` whose key is not a Spleen bitmap key (`"spleen-..."`), it resolves the glyph source first from `RasterBackend(..., fonts=...)` (an optional mapping, iterable or single font passed by the caller) and then from a thread-safe weak + bounded-LRU registry populated when fonts or measurers are constructed. An unknown key raises `FontError` and never falls back to Spleen.

4. **Glyph drawing and caching.** `RasterBackend` draws TrueType glyphs at fractional positions using `self.path_rasterizer.fill(path, transform, "nonzero", clip)` (ADR 0022), flipping font-space Y into device coordinates. Glyph coverage masks are cached per `(font.key, glyph_id, size, qx, qy)` with subpixel offsets quantized to 1/4 pixel, under an 8 MiB byte budget (`GLYPH_CACHE_BYTES`). Text decorations, `text-shadow`, `background-clip: text`, `opacity` groups and `transform` layers keep working; `TextBackend` is unchanged, and `BitmapFontMeasurer` remains the default.

5. **Replacing the parser or rasterization.**
   - **Parser:** `VectorFont` is a runtime-checkable protocol (`key`, `units_per_em`, vertical and underline metrics, `glyph_id`, `advance_width`, `left_side_bearing`, `kerning`, `glyph_path`, `glyph_bounds`). A caller with a native font library implements `VectorFont` and passes it to `TrueTypeMeasurer(custom_font)` (and optionally `RasterBackend(..., fonts=custom_font)`).
   - **Rasterization:** Passing `path_rasterizer=` to `RasterBackend` replaces glyph outline filling through the existing `PathRasterizer` protocol (ADR 0022); `RasterBackend` gives each custom `path_rasterizer` its own glyph mask cache so the replacement is never bypassed, validates every returned mask with `check_mask`, and never hides failures.

## Consequences

- `DrawText` and `DisplayList` remain unchanged; existing golden dumps for bitmap fonts stay identical.
- Any `TrueTypeFont` or `VectorFont` failure surfaces as an error instead of falling back to Spleen.
- Font matching (`font-family` lists, weights/styles, `@font-face`), `GPOS`/`GSUB` shaping, CFF2, hinting and variable font variations stay out until step 6h and later steps.
