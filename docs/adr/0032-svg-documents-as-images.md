# 0032. SVG documents as images

- Status: Accepted
- Date: 2026-12-23

## Context

Step 6e-2 ([ADR 0029](0029-inline-svg-painting.md)) implemented inline `<svg>` painting in `renderer.svg` (`build_svg_tree` and `paint_svg`). Meanwhile, external SVG images in `<img>`, CSS `background-image`, `list-style-image`, and `content: url()` only read their natural size in `renderer._svg` (`svg_natural_size`), leaving `ReplacedBox.image` as `None` and recording an `UnsupportedImageError` in `Page.image_errors`.

Because `ImageDecoder.decode` ([ADR 0019](0019-replaceable-components-and-image-decoders.md)) returns a fixed-pixel `DecodedImage` while an SVG image may lack pixel dimensions (having only a `viewBox` ratio or no dimensions at all) and must remain sharp when scaled by layout, `object-fit`, `background-size`, or CSS transforms, external SVG images need a vector image representation integrated with `DisplayList` and `RasterBackend`.

## Decision

1. **Parsing (`renderer.svg._document`).** Standalone SVG files (`http(s)`, `file`, and `data:` URLs) are parsed with `xml.parsers.expat` into an isolated `dom.Document` of SVG-namespace elements. Parsing processes input in chunks to report progress and allow cancellation through `utils.progress` ([ADR 0020](0020-progress-reports-and-cancellation.md)), and enforces the same entity-expansion bounds as `renderer._svg` across the whole document: parameter entities, external entities, nested entity references, and any entity whose length times the document's `&` count exceeds 1 MiB are refused as `ImageDecodeError`. Malformed XML or a non-SVG root element also raises `ImageDecodeError` (never a silent blank). User-supplied `ImageDecoder` instances in `Page(image_decoders=...)` run before the built-in SVG front end under [ADR 0019](0019-replaceable-components-and-image-decoders.md), so callers can still replace SVG decoding with a native raster decoder.
2. **Styling and isolation.** Each SVG document is styled with its own `css.StyleResolver` (`user_agent=css.default_stylesheet()`, `document_mode="no-quirks"`), collecting only its own `<style>` sheets and SVG presentational hints. Page stylesheets never enter the SVG tree and SVG styles never affect the page. Matching Chrome 158, SVG images enforce browser image-mode isolation:
   - no scripts are executed;
   - no external subresources are fetched (`<image href>`, `<use href>` to external files, `@import`, `url()` fonts);
   - `data:` URLs inside `<style>` `@import` (`data:text/css`) and `<image href>` (`data:image/...`, capped at nested SVG depth 4) are allowed as measured in Chrome 158, while external and self-referencing `<image>`/`<use>` targets are ignored without fetching or recursing;
   - no links or user interaction;
   - SMIL/CSS animations stay frozen at frame 0 (animation elements are non-rendered).
3. **Image pipeline (`SvgImage` in `DrawImage` / `DrawTiledImage`).** SVG becomes a vector image kind (`SvgImage`) rather than extending `ImageDecoder` to negotiate draw sizes. `DrawImage.image` and `DrawTiledImage.image` accept `Image | SvgImage`, and `ReplacedBox.svg_image` carries `SvgImage` while `ReplacedBox.image` remains `Image | None` (`None` for SVG images). Keeping `ReplacedBox.image` `None` preserves `TextBackend`'s existing behaviour: text mode shows `[alt]` (or reserves layout space when `alt` is empty) without rasterizing SVG to terminal graphics. Carrying `SvgImage` in `DrawImage` and `DrawTiledImage` lets `layout.replaced`, `object-fit`, `background-size`/`background-repeat`, `list-style-image`, `content`, `DrawTextClip`, and `backends._transform` (including CSS `transform: scale(...)`) work uniformly without new display-list command types.
4. **Drawing at target size.** `RasterBackend` asks `SvgImage` for RGBA pixels at the final snapped draw size `(dw, dh)` or tile size `(tw, th)` (including fractional `background-size` and CSS transforms) using `build_svg_tree` and `paint_svg` through the backend's `PathRasterizer`. When a standalone SVG has no `viewBox`, an axis with an explicit root dimension scales by `dest / natural` while an axis without one uses 1:1 CSS pixels, matching Chrome 158; root `background-color` and root `opacity` are applied to the SVG viewport. For oversized draws whose pixel area exceeds the cache threshold (such as `width="1e9"`), only the visible clipped window is rasterized directly without allocating a full-size buffer.
5. **Caching.** Each `SvgImage` maintains an LRU raster cache keyed by `(width, height)` for the built-in `BuiltinPathRasterizer` with a 16 MiB byte budget (`DEFAULT_RASTER_CACHE_BYTES`). Repeated `<img>` elements of the same SVG parse and style once and rasterize once per draw size; repeated background tiles reuse the single cached tile raster.

## Consequences

- `ImageDecoder` and `decode_image` stay fixed-pixel per [ADR 0019](0019-replaceable-components-and-image-decoders.md); `Page` only treats `image/svg+xml` as natively supported in `<picture>`/`srcset` (`_sources.py`) and `image-set()`, while `decode_image(svg_bytes)` without a caller SVG decoder continues to raise `UnsupportedImageError`.
- Existing `DisplayList` transforms, rounded clips, `DrawTextClip`, and tiled background logic apply to SVG images without duplicating layout or painting code.
- SVG image gaps follow inline SVG (`renderer.svg`): patterns, `mask` and filters. Gradients and `clip-path` came with step 6i-1, and `<text>` with step 6i-2 ([ADR 0038](0038-svg-text.md), including which fonts an SVG image gets).
