# 0006. Renderer display list and output backends

- Status: Accepted
- Date: 2026-11-30

## Context

The renderer must produce very different outputs from the same page: a GUI window (drawn by one of several toolkits), a raw RGBA buffer, a PNG file, and a character grid for text-mode browsing. It must also stay pure Python and free of any toolkit dependency, while GUI shells will want to use native drawing and text for speed and quality.

## Decision

1. Rendering has two stages: **layout** (box tree with positions and sizes) and **paint**, which produces a **display list**, a flat, backend-independent sequence of drawing commands (rectangles, borders, text runs, images, clip and transform stack operations).
2. Output backends consume the display list:
   - `RasterBackend` rasterizes into an RGBA `bytearray` in pure Python.
   - `write_png` encodes a raster buffer with `zlib` and `struct`.
   - `ui` shells implement a small `Surface` protocol and draw commands with their toolkit.
3. The text-mode backend works from the **layout tree** rather than the pixel display list, because a character grid needs structural information (which text belongs to which link, block boundaries) that pixel commands lose. It shares layout with the other backends but uses a character-cell metric for measuring text.
4. Text measurement goes through an interface, so a `Surface` can supply native font metrics while headless backends use the renderer's own fonts.

## Consequences

- Adding an output target means writing a backend, not touching layout or paint.
- Display lists can be cached, diffed for partial repaint, serialized for debugging, and compared in tests (layout and paint tests do not need to compare pixels).
- Text layout depends on the backend's font metrics, so the same page lays out slightly differently in different backends. This is expected, as in other browsers across platforms.
- The text backend has a separate code path from paint and must be kept in sync as layout features are added.
