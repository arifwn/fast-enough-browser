# `fastenough.renderer`

## Purpose

Turn a styled document into output: pixels in a GUI surface, a raw RGBA buffer, a PNG file, or a character grid for a text-mode browser. It is pure Python so that it can be used headlessly in other projects (screenshots, thumbnails, HTML-to-image, HTML-to-text), and it has no knowledge of any particular windowing toolkit.

## Scope

In scope:

- Box tree generation from the DOM and computed styles (`display`, anonymous boxes, pseudo-elements later).
- Layout: block and inline formatting contexts first (line breaking, inline boxes, margins and margin collapsing), then floats, positioning, tables, flexbox, grid, in roughly that order.
- Painting into a **display list**: a flat list of backend-independent drawing commands (fill rectangle, draw border, draw text run, draw image, push/pop clip, push/pop transform).
- Output backends that consume a display list (see [ADR 0006](../adr/0006-renderer-display-list-and-output-backends.md)):
  - `RasterBackend`: software rasterizer into an RGBA `bytearray`.
  - `PNGWriter`: encodes an RGBA buffer as PNG using only `zlib` and `struct`.
  - `TextBackend`: maps the layout onto a grid of styled cells (lynx/w3m style): each cell has a character, foreground and background RGB colors, bold/italic/underline/strikethrough, and the link or form field it belongs to. It keeps full colors; reducing them to a terminal's color depth is `ui`'s job ([ADR 0012](../adr/0012-terminal-color-images-and-pixel-mode.md)).
  - Image-to-cells conversion for text output: scales a decoded image to its box in cells and draws it with half blocks, quadrant or sextant blocks, braille patterns or an ASCII brightness ramp, with dithering for low color depths (ADR 0012).
  - `Surface` protocol: implemented by `ui` shells to draw with native or toolkit primitives (for example hardware-accelerated rectangles and native text).
- Hit testing (which element is at a point), needed by `ui` for clicks and hover.
- Image decoding in pure Python for the formats a browser needs most: PNG first (stdlib `zlib`), then GIF, then baseline JPEG. Decoders can be swapped for native ones by `ui`.

Out of scope:

- Fetching images or fonts (the caller supplies a loader).
- Windowing, input, scrolling chrome (`ui`). `renderer` renders a viewport given a size and scroll offset.
- Style computation, which is delegated to `css`.

## Dependencies

Python standard library, `fastenough.utils`, `fastenough.dom`, `fastenough.css`. Must not import `net`, `js`, `webapi` or `ui`. Optional native accelerators (for example a C rasterizer) would go behind extras and be optional at import time.

## Public API sketch

Illustrative, not final.

```python
from fastenough import dom, renderer

doc = dom.parse(html)
page = renderer.Page(doc, viewport=(1024, 768), loader=my_loader)
page.layout()

# pixels
buf = renderer.RasterBackend(1024, 768)
page.paint(buf)
buf.rgba  # bytearray, len == 1024 * 768 * 4
renderer.write_png(buf, "out.png")

# text mode
grid = renderer.TextBackend(columns=80)
page.paint(grid)
print(grid.to_string())

# hit testing for ui
element = page.element_at(x=120, y=48)
```

`Surface` protocol sketch for `ui` backends:

```python
class Surface(Protocol):
    def fill_rect(self, rect, color): ...
    def draw_text(self, origin, text_run, font, color): ...
    def draw_image(self, rect, image): ...
    def push_clip(self, rect): ...
    def pop_clip(self): ...
    # lets ui supply native fonts
    def measure_text(self, text, font) -> TextMetrics: ...
```

## Internal structure (planned)

```
fastenough/renderer/
  __init__.py
  boxes.py           box tree
  layout/            block.py, inline.py, text.py (line breaking), later float/position/table/flex/grid
  paint.py           box tree -> display list
  display_list.py    command types
  backends/
    raster.py        RGBA software rasterizer
    png.py           PNG encoder
    text.py          character-grid backend (styled cells)
    cellart.py       images as character-cell art (blocks, braille, ASCII)
    surface.py       Surface protocol and the adapter that drives it
  fonts/             font loading, metrics, glyph rasterization
  images/            png.py, gif.py, jpeg.py decoders
```

## Current state

Empty directory.

## Roadmap

1. Block layout with text in a fixed-width bitmap font, `TextBackend` and `RasterBackend`, PNG output. This is enough for a headless "render a simple page" demo.
2. Inline layout with proper line breaking, proportional fonts, colors and borders. `TextBackend` cells carry CSS colors and text attributes from here on.
3. Images, then floats and positioning. In text output, images become character-cell art (half blocks first, then braille, quadrants, sextants and ASCII).
4. Hit testing and incremental re-layout for `ui`.
5. Tables, flexbox, grid.

## Consumers outside the browser

The planned sibling projects in [../architecture.md](../architecture.md#planned-sibling-projects) use the renderer headlessly. The HTML to PDF generator consumes the display list with its own PDF writer and needs layout fragmentation into pages, so the display list must stay a documented, backend-independent interface ([ADR 0006](../adr/0006-renderer-display-list-and-output-backends.md)) and text runs must carry enough font information to embed fonts. The above-the-fold CSS generator needs the border box of each element after layout. The website thumbnail generator needs `RasterBackend`, the PNG writer and image downscaling.

## Open questions

- **Fonts without native dependencies.** Options: (a) bundle a bitmap font, simplest but not scalable; (b) a pure Python TrueType/OpenType parser and glyph rasterizer, which is a real project in itself; (c) let `Surface` implementations provide text measurement and drawing, so GUI shells use native text while headless output uses (a) or (b). Likely answer: (c) plus (a) first, then (b).
- **Text shaping and bidi.** Complex scripts need shaping (what HarfBuzz does) and the Unicode bidi algorithm. Start with simple left-to-right text and per-character advance widths.
- **Rasterizer performance.** Pure Python per-pixel loops are slow. Mitigations: work on spans instead of pixels, use `bytearray` slice assignment for fills, cache rendered glyphs, and accept that `ui` backends will usually draw with toolkit primitives instead.
- How the text backend represents layout features that do not map onto a grid (overlapping boxes, positioned elements).
- **Raster speed for the terminal's pixel mode** ([ADR 0012](../adr/0012-terminal-color-images-and-pixel-mode.md)). Pixel mode rasterizes the whole viewport on every change, so it is the most demanding user of `RasterBackend`. Rasterizing a strip taller than the viewport, painting only damaged regions and caching glyphs all help; whether pure Python is fast enough for comfortable scrolling is not known yet.
