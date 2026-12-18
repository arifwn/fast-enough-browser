# `fastenough.renderer`

## Purpose

Turn a styled document into output: pixels in a GUI surface, a raw RGBA buffer, a PNG file, or a character grid for a text-mode browser. It is pure Python so that it can be used headlessly in other projects (screenshots, thumbnails, HTML-to-image, HTML-to-text), and it has no knowledge of any particular windowing toolkit.

## Scope

In scope:

- Box tree generation from the DOM and computed styles (`display`, anonymous boxes, pseudo-elements later).
- Layout: block and inline formatting contexts first (line breaking, inline boxes, margins and margin collapsing), then floats, positioning, tables, flexbox, grid, in roughly that order.
- Painting into a **display list**: a flat list of backend-independent drawing commands (fill rectangle, draw border, draw text run, draw image, draw tiled background image, push/pop clip, push/pop transform).
- Output backends that consume a display list (see [ADR 0006](../adr/0006-renderer-display-list-and-output-backends.md)):
  - `RasterBackend`: software rasterizer into an RGBA `bytearray`.
  - `write_png`: encodes an RGBA buffer as PNG using only `zlib` and `struct`.
  - `TextBackend`: maps the layout onto a grid of styled cells (lynx/w3m style): each cell has a character, foreground and background RGB colors, bold/italic/underline/strikethrough, and the link or form field it belongs to. It keeps full colors; `TextGrid.to_ansi(depth)` writes them as SGR escape sequences at a depth the caller chooses, while detecting the terminal's depth is `ui`'s job ([ADR 0012](../adr/0012-terminal-color-images-and-pixel-mode.md), [ADR 0017](../adr/0017-terminal-output-in-renderer.md)).
  - Image-to-cells conversion for text output: scales a decoded image to its box in cells and draws it with half blocks, quadrant or sextant blocks, braille patterns or an ASCII brightness ramp, with dithering for low color depths (ADR 0012).
  - Terminal graphics encoders (`renderer.terminal`): the kitty graphics protocol, iTerm2 inline images and sixel, as pure functions from an RGBA image and a cell placement to escape sequences ([ADR 0017](../adr/0017-terminal-output-in-renderer.md)).
  - `Surface` protocol: implemented by `ui` shells to draw with native or toolkit primitives (for example hardware-accelerated rectangles and native text).
- Hit testing (which element is at a point), needed by `ui` for clicks and hover.
- Image decoding in pure Python for the formats a browser needs most: PNG (stdlib `zlib`), JPEG (sequential and progressive), GIF (with all frames) and WebP (lossy, lossless and alpha; the first frame of an animation). Decoders can be swapped for native ones by `ui`.

Out of scope:

- Fetching images or fonts (the caller supplies a loader).
- Windowing, input, scrolling chrome (`ui`). `renderer` renders a viewport given a size and scroll offset.
- Style computation, which is delegated to `css`.

## Dependencies

Python standard library, `fastenough.utils`, `fastenough.dom`, `fastenough.css`. Must not import `net`, `js`, `webapi` or `ui`. Optional native accelerators (for example a C rasterizer) would go behind extras and be optional at import time.

## Public API sketch

The text-mode, pixel/PNG, image-scaling, and terminal-graphics parts are pinned for steps 1a–1d; `Surface` and hit testing are illustrative.

```python
from fastenough import dom, renderer

doc = dom.parse(html)
# optional keywords: url= (the document URL, for links, stylesheets, and images),
# measurer= (None defaults to BitmapFontMeasurer()), resolver=, loader=,
# image_decoders= (preferred over the built-in ones)
page = renderer.Page(
    doc,
    viewport_width=1024,
    viewport_height=720,
    url="https://example.com/",
    loader=loader,  # url -> bytes | str | (bytes, encoding) | Resource | None
    image_decoders=(),
    progress=None,
)
# the box tree root; each box keeps its element, computed style and border-box Rect
# optional keywords: width=, measurer=, force_wrap=False
root = page.layout()

# text mode (steps 1a, 1c): a TextGrid (overflow="grow" or "wrap",
# images="halfblocks" | "quadrants" | "sextants" | "braille" | "ascii" | "alt" | "none")
grid = renderer.TextBackend(
    columns=80, ascii=False, overflow="grow", images="halfblocks"
).render(page)
# grid.columns is the requested width; grid.width is the widest row (>= columns)
# grid.images lists ImagePlacement(row, column, rows, columns, image, source) for terminal overlays
# plain text
print(grid.to_string())
# plus a numbered list of links, like `lynx -dump`
print(grid.to_string(references=True))
# depth: "truecolor", "256", "16" or "none"
print(grid.to_ansi(depth="truecolor"))
# rows of Cell(char, fg, bg, bold, italic, underline, strike, link)
grid.rows

# pixels (steps 1b–1d)
dl = page.display_list(width=None, measurer=None, force_wrap=False)
size = page.content_size(width=None, measurer=None)
buf = renderer.RasterBackend(1024, 768, background=(255, 255, 255, 255))
page.paint(buf, scroll_x=0, scroll_y=0)
buf.rgba  # bytearray, len == 1024 * 768 * 4, straight alpha
page_img = buf.to_image()  # immutable Image snapshot
scaled = renderer.scale_image(page_img, 512, 384)
png = renderer.encode_png(buf.width, buf.height, buf.rgba)
img = renderer.decode_png(png)  # Image(width, height, rgba)
photo = renderer.decode_jpeg(data, max_pixels=50_000_000)  # upright Image
animation = renderer.decode_gif(
    data, max_pixels=50_000_000, max_frames=None
)  # DecodedImage, every frame composited
renderer.write_png(buf, "out.png")

# image decoders (step 6a, ADR 0019)
decoded = renderer.decode_image(
    data, decoders=(), mime_type=None, max_frames=None, max_pixels=50_000_000
)  # DecodedImage(frames=(ImageFrame(image, duration_ms), ...), loop_count)
decoded.width, decoded.height, decoded.image, decoded.is_animated
page.image_errors  # {resolved URL: exception} for images that failed

# terminal graphics (step 1d, ADR 0017)
from fastenough.renderer import terminal

kitty_bytes = terminal.encode_kitty(img, columns=40, rows=15)
iterm2_bytes = terminal.encode_iterm2(img, columns=40, rows=15)
sixel_bytes = terminal.encode_sixel(img, width=320, height=240)
term_dump = terminal.grid_to_terminal(grid, protocol="kitty", depth="truecolor")

# hit testing for ui (later)
element = page.element_at(x=120, y=48)
```

A `Page` collects `css.document_stylesheets(document, url=url, loader=loader)` once and keeps one `css.StyleResolver` per layout width, each built with a `css.media.MediaContext` of `(width, viewport_height)` (default `1024×720`), because media queries and viewport units are evaluated when a resolver is built. `viewport_width` is the width `page.layout()` uses by default, and `viewport_height` (snapped via the measurer) sets the initial containing block's height. Layouts and display lists are cached per `(measurer, width, force_wrap)`: `TextBackend.render` asks for the `columns × 8` CSS pixel layout with a `CellMeasurer`, which gets its own resolver, while `Page(measurer=None)` uses `BitmapFontMeasurer()` by default. A caller-supplied `resolver=` is used as is for every width. Images (`<img>`) are resolved against `page.base_url` and loaded lazily at most once per URL (caching both decoded `Image`s and failures), with `data:` URLs decoded directly without invoking `loader`. A broken image renders as its `alt` text (see [Custom image decoders](#custom-image-decoders) for how it is reported).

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

## Custom image decoders

`Page(image_decoders=[...])` and `decode_image(data, decoders=[...])` take objects with the `ImageDecoder` shape ([ADR 0019](../adr/0019-replaceable-components-and-image-decoders.md)):

- `mime_types`: lowercase essences, such as `("image/webp",)`.
- `matches(header)`: whether the first 1,024 bytes (or fewer) are a format it decodes.
- `decode(data, request)`: a `DecodedImage` whose frames are the full canvas, already composited. It returns at most `request.max_frames` frames (`Page` asks for one) and at most `request.max_pixels` pixels over all of them. Frames are returned upright, with the file's orientation applied. `duration_ms` is the file's own value; minimum delays, such as the 100 ms browsers give very short ones, are up to the player.
- `request.progress`: `None`, or a `progress(done, total)` function (`total` may be `None`) that a decoder may call to say how far it is. It raises to cancel, so a decoder should let that pass; the engine raises it again if it does not. A decoder that ignores it works as before.

The caller's decoders are asked before the built-in ones. The bytes decide first; the MIME type (from a `Resource` loader result or a `data:` URL) is used only when no decoder's `matches` accepts them. The chosen decoder is final: when it fails, the image is broken, and no other decoder is tried.

`Page.image_errors` maps the resolved URL of each failed image to its exception, and one warning per URL goes to the `fastenough.renderer` logger. The stored exceptions carry no traceback, since its frames would keep the page alive; the logger has it at debug level. It covers decoding errors and unsupported formats (`ImageDecodeError`, `UnsupportedImageError`), loader exceptions, a loader that returns `None` (`ImageLoadError`) or something that is not bytes, and malformed `data:` URLs. An empty `src`, and external images of a page without a loader, are not failures. Images load lazily, so the dictionary is complete after a layout with images (`<img>`) and `display_list()` (background images too).

### The built-in WebP decoder

`decode_webp` and `WebpDecoder` read lossy (`VP8 `, with or without `ALPH`), lossless (`VP8L`) and extended (`VP8X`) files. Its reference is libwebp 1.6, `dwebp -nofancy -nodither`, whose pixels it gives exactly; where a file is unusual it does what Chrome does. Both pixel limits, on the canvas and on the stored picture, are checked before anything is decoded.

Known differences:

- **Chroma** of lossy pictures is replicated, as in the JPEG decoder. Chrome and `dwebp` by default interpolate it, so colours differ slightly along sharp edges of colour.
- **Animation:** only the first frame, placed on a transparent canvas, with its duration and the file's loop count. The result has one frame also when `max_frames` is `None`, which elsewhere means every frame. The frames after it are not read, so damage there goes unnoticed (Chrome rejects such a file).
- **ICC profiles** are not applied.
- **Orientation** in `EXIF` is not applied, unlike JPEG. Chrome does not apply it either.
- **Broken files** raise `ImageDecodeError`, also where Chrome shows a blank or partial picture, such as for a short `ALPH` chunk. A chunk is never read past its size; `dwebp` does so for some damaged files.
- `ALPH` in a file whose `VP8X` lacks the alpha flag is ignored for a still picture, as in Chrome (`dwebp` applies it). The alpha of `VP8L` pixels is used whatever the flags say.
- A `VP8X` file with a second picture is an error; in a simple file, what follows the first picture is not decoded.

Pure Python takes about 2 s per megapixel for a lossy photo and 1 to 2 s for a lossless one. A native decoder can take its place. An example adapter over Pillow, which is not a dependency of `fastenough`, and which wins over the built-in decoder:

```python
import io

import PIL.Image

from fastenough import renderer


class PillowWebPDecoder:
    mime_types = ("image/webp",)

    def matches(self, header):
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"

    def decode(self, data, request):
        with PIL.Image.open(io.BytesIO(data), formats=["WEBP"]) as source:
            count = min(source.n_frames, request.max_frames or source.n_frames)
            if source.width * source.height * count > request.max_pixels:
                raise renderer.ImageDecodeError("image exceeds max_pixels")
            frames = []
            for index in range(count):
                source.seek(index)
                rgba = source.convert("RGBA")  # loads the frame and its duration
                duration = source.info.get("duration", 0) if source.is_animated else 0
                image = renderer.Image(*rgba.size, rgba.tobytes())
                frames.append(renderer.ImageFrame(image, int(duration)))
            loop = source.info.get("loop", 1)
            return renderer.DecodedImage(tuple(frames), loop)
```

## Choosing an image

An `<img>` shows one image, chosen while the box tree is built (`renderer/_sources.py`, the HTML Standard's "Images" section), from `src`, `srcset`, `sizes` and the `<source>` elements before it in its `<picture>`:

- A `<source>` is used when its `srcset` has a candidate, its `media` matches and its `type`, if any, is one a decoder handles (`image/svg+xml` only when the caller's decoder lists it). The first usable one decides, and the `<img>`'s own attributes are then ignored.
- `sizes` is read for the viewport of the resolver's `MediaContext`: the first entry with a matching media condition and a valid length, else `100vw`. Font-relative lengths use the initial font size. `auto` is passed over, since the layout width is not known when images load.
- The pixel density is the `resolution` of that `MediaContext`, 1 for a plain `Page`; `image-set()` uses the same. Of the candidates, the one with the lowest density that is at least this wins, else the one with the highest, and of equal densities the first. This is what Chrome 2026 does at every `--force-device-scale-factor` tried.
- Only the chosen URL is fetched. If it fails, the `<img>` shows its `alt` text and no other candidate is tried. `loading=lazy` images load like the others.

The natural size is the pixel size divided by the density. It belongs to the box (`ReplacedBox.natural`), since one cached `Image` can be shown at two densities; drawing uses all the pixels. A `0x` descriptor counts as `1x` for the size (Chrome makes a box of 33 million pixels), and no natural size is above 100,000 pixels.

**SVG images** cannot be drawn until step 6f, but their natural size is read from the root element's `width`, `height` and `viewBox` (`renderer/_svg.py`), so the page around them does not move. Each of width, height and ratio may be missing; an image with only a ratio stretches to its containing block and counts as 0 wide in min-content and max-content sizes. The box paints its background and border and, with an `alt` text, that text on one line, clipped to the box; in text mode an image with `alt` shows `[alt]` as any missing image does. `Page.image_errors` still lists the image as unsupported. Only the text up to the root's start tag is parsed, at most 1 MiB; external entities are not read, and a file that declares parameter entities, entities referring to entities, or entities that could expand past 1 MiB is not read at all. A decoder of the caller's that takes SVG replaces all of this.

## Text mode

One layout engine serves every backend ([ADR 0006](../adr/0006-renderer-display-list-and-output-backends.md) point 3). Text mode differs only in its measurer, `CellMeasurer`:

- One column is 8 CSS pixels and one row 16, so the viewport is `columns × 8` pixels wide. Every line of text is exactly one row, whatever `font-size` and `line-height` say; `vertical-align` shifts snap to whole rows, so `sup` and `sub` stay on the row of their line.
- Character widths: East Asian width W and F take two columns, general categories Mn, Me and Cf take none (they attach to the previous cell), everything else takes one, Ambiguous included.
- Snapping happens inside layout, through the measurer's `snap_inline(px)` and `snap_block(px)` (the identity for raster measurers), never in the backend. It applies to margins, padding, border widths and explicit sizes, so every border box starts and ends on the grid. Rounding is half up (`floor(px / unit + 0.5)`), not Python's `round`: the body's 8px margin becomes one column and one row, `p { margin: 1em }` one blank line, `padding-left: 5px` one column.
- A border width snaps like any length, so a 1px border on non-table boxes disappears (drawing borders with box-drawing characters for non-table boxes is a later `TextBackend` feature; `<hr>` uses a 1-row special case). For tables:
  - Any two horizontally adjacent columns that both have a non-zero width after snapping always keep at least one blank column between them when no border line separates them (per column boundary, so `colspan` cells align and zero-width spacer columns add no gap).
  - A visible table or cell border (style not `none` or `hidden`, width > 0) takes 1 cell (1 row horizontal, 1 column vertical). Tables with any visible cell/row/column border lay out as if `border-collapse: collapse` were set so adjacent cells share one border line; tables without visible cell borders keep separate-model spacing.
  - Borders draw with light box-drawing characters (`─ │ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼`), `double` borders with `═ ║` and their junctions (`╔ ╦ ╬ ...`, plus mixed single/double junctions `╒ ╓ ╕ ╖ ╘ ╙ ╛ ╜ ╞ ╟ ╡ ╢ ╤ ╥ ╧ ╨ ╪ ╫`), and `ascii=True` with `-`, `|`, and `+`, taking the border color as `fg`. Wide tables follow `overflow="grow"`/`"wrap"` without breaking the grid.
- For CSS Grid containers in text mode: cumulative track start/end edges are snapped via `snap_inline`/`snap_block` (so e.g. `1fr 1fr 1fr` across 79 columns covers the container without rounding drift), `column-gap` greater than zero never snaps below one column (keeping items in neighbouring columns separated), and `row-gap` snaps normally.
- Default colors stay unset: a cell's `fg` is `None` only when it equals the default text color (CanvasText, black in css's light-scheme table) **and** the cell's `bg` is `None`, and its `bg` is `None` when it equals Canvas (white) or is transparent. Thus a plain page without author colors produces no color escape sequences and keeps the terminal's own theme, while black text on an explicit non-default background keeps `fg = (0, 0, 0)` so it stays legible. The root element's (or `<body>`'s when root is transparent) background fills the entire canvas grid. Whether to show page colors in full, foreground only or not at all is `ui`'s choice ([modules/ui.md](ui.md), Open questions).
- Overflow and line breaking: `TextBackend(..., overflow="grow")` (default) lets rows grow past `columns` where text or boxes overflow. Every row holds at least `columns` cells and only rows with overflowing content are longer, so rows may differ in length (`grid.width` is the widest; check `len(row)` before indexing past `columns`). A rectangular grid would cost rows × widest line, which one long word on a long page turns into gigabytes. Unstyled spaces past `columns` (the hanging trailing spaces of `pre-wrap` lines) are trimmed; `overflow="wrap"` passes `force_wrap=True` to `Page.layout(...)` so overflowing text runs (including `white-space: nowrap` and `pre`) break between grapheme clusters at `columns` (explicitly wide boxes such as `width: 2000px` still widen the grid). Content left of column 0 (negative margins) is always clipped. Boxes with `overflow` other than `visible` clip their descendants' text, backgrounds, and image cells (with `ImagePlacement.source` cropped consistently) to the snapped padding box; `background-image` is ignored in text mode, and `inline-block` boxes lay out and snap through `CellMeasurer` as atomic inline boxes.
- Form controls: a thin border snaps away at 8 by 16 pixel cells, so a control takes the common form of text browsers. Its border is dropped and its padding becomes the cells of the decorations (one a side, two for a button), which layout reserves, so they never overlap neighbouring text. A text input is `[value     ]` with `_` in its empty cells, a button `[ Go ]`, a check box `[x]` or `[ ]`, a radio button `(*)` or `( )`, a closed select `[one      v]`, and a text area or list box one bracketed line per row. All decorations are ASCII, also with `ascii=False`, and a password shows `*`. `appearance: none` keeps the brackets, since the control would otherwise be invisible, and drops only the `v`. A control keeps at least one row, whatever its CSS height. A file input is `[ Choose File ] No file chosen`, a range `[----o-----]`, a color input `[#ff0000]`, a progress bar `[#####.....]` (indeterminate `[..........]`) and a meter `[=====.....]`, each ten cells wide by default. A value of 0 fills nothing and only a full value fills every cell; the thumb of a range sits at an end only for the lowest or highest value. A rendered `<legend>` has its own row above the content and is not drawn on the border.
- Grid bounds: `TextBackend(..., max_rows=100_000, max_width=10_000, max_cells=10_000_000)` bounds memory and runtime against hostile pages (e.g. `height: 1e9px` or `width: 1e9px`): rows at or below `max_rows`, cells at or right of `max_width` and cells beyond a total of `max_cells` are not allocated and content there is dropped (the total budget exists because the first two multiply: 100,000 rows of 10,000 cells would be a billion cells), with `TextGrid.truncated` set to `True` when anything is cut (`None` disables a limit).
- `<img>` uses the same replaced-element sizing snapped through `CellMeasurer` (8×16 px cells) and renders as character-cell art via `TextBackend(..., images="halfblocks")` (`"halfblocks"`, `"quadrants"`, `"sextants"`, `"braille"`, `"ascii"`, `"alt"`, or `"none"`; `ascii=True` defaults to `"ascii"` and never emits non-ASCII characters). Failed/missing images fall back to bracketed `alt` text (`[logo]`, nothing for an empty alt). `TextGrid.images` records `ImagePlacement(row, column, rows, columns, image, source)` for every drawn image (except `"alt"` and `"none"`): the cells it covers and `source`, the part of the image shown there in image pixels. `object-fit`/`object-position` place the image as in the raster backend; an image clipped by its content box or the grid's edges is cropped (its cells are a window of the full image's cells, same scale and dither phase, through `render_image_cells(..., window=...)`), never squeezed into the visible cells. Text and inline backgrounds sit on their fragment's baseline row (baseline minus one row), so text beside a taller inline image shares its bottom row as in the raster backend. Cell art costs about 8 µs per cell, far more than text, so `max_image_cells=100_000` bounds the art cells per render: cells past it stay blank (still covered by the placement) and `truncated` is set.
- **Transforms** (step 6d-2c-2): a transformed box and everything in its stacking context moves by the distance its matrix moves the centre of its border box, rounded to whole columns and rows (half up), and is never rotated or scaled. `translate(-50%, -50%)` centring and a `scale(.9)` card land where a browser puts them. Moves of nested transforms add up, clips inside move with the content while clips of ancestors stay, a matrix that cannot be inverted hides the content, and the grid grows to the right and down to hold what was moved.
- **Control characters.** A page can hold any character, and a terminal obeys the control characters it is sent (`&#27;]52;...` writes the clipboard). `TextGrid.to_string`, `TextGrid.to_ansi` and `terminal.grid_to_terminal` therefore write U+FFFD for C0, C1, DEL and the line separators, drop bidirectional embeddings, overrides and isolates, and percent-encode all of them in link URLs (`renderer/_terminal_safe.py`). This happens where the text is written, so every source of page text is covered. `Cell.char` and `Cell.link` keep the page's own text: code that writes cells to a terminal itself must clean them.
- `terminal.grid_to_terminal(grid, *, protocol=None, depth="truecolor", cell_size=(8, 16))` turns a `TextGrid` into a scrolling byte stream: when `protocol` is `None` it returns `grid.to_ansi(depth)` as UTF-8; when `protocol` is `"kitty"`, `"iterm2"` or `"sixel"`, each `ImagePlacement` reserves `rows - 1` lines with newlines + `CSI n A`, saves the cursor (`ESC 7`), moves to `column + 1` (`CSI n G`), emits the protocol image, restores (`ESC 8`), and skips covered cells on every row with `CSI n C` so image pixels are never overwritten by spaces. Shared `Image` objects in kitty transmit once with an `image_id` and place afterward; sixel placements whose pixel count would exceed `16_000_000` keep their cell art.

## Internal structure

Scaffolded; each module's docstring says what it is for and which roadmap step fills it.

```
fastenough/renderer/
  __init__.py          public API
  geometry.py          Point, Size, Rect, Edges (CSS px floats)
  page.py              Page: document + StyleResolver; layout(), paint()
  boxes.py             box tree generation
  _sources.py          srcset, sizes and picture: which image, at what natural size
  _svg.py              the natural size of an SVG image, from its root element
  _terminal_safe.py    removes control characters from page text that a terminal may show
  forms.py             what a form control's attributes make it show
  widgets.py           generated images: check box, radio button, select arrow, range thumb, gauge colours
  layout/
    block.py           block formatting context, margin collapsing
    inline.py          inline formatting context, line boxes
    intrinsic.py       min-content and max-content intrinsic sizes
    text.py            white-space processing, line-break opportunities
    replaced.py        replaced elements (<img>)
    control.py         form control sizes, centring, gauges and text-mode decorations
    fieldset.py        a fieldset's rendered legend on its top border
    float.py           float exclusions and placement
    position.py        relative, sticky, absolute, fixed positioning
    table.py           CSS 2.2 §17 & CSS Tables 3 grid, sizing, borders
    grid.py            CSS Grid 2 tracks, placement, sizing, alignment, baselines, abspos
  _stacking.py         Appendix E stacking context tree (shared by painters)
  fonts/
    metrics.py         TextMeasurer protocol, CellMeasurer
    bitmap.py          bundled bitmap font (ADR 0016); TrueType later
  display_list.py      display list command types
  vector/              paths, transforms, strokes, the anti-aliased filler and its mask (ADR 0022)
    path.py            Path (M/L/Q/C/Z, immutable, hashable), PathBuilder with SVG arcs
    transform.py       Transform, the affine matrix of CSS matrix()
    fill.py            flattening, edge table, exact and sampled coverage
    stroke.py          Stroke and the stroke outline: joins, caps, dashes
    mask.py            Mask, the sparse coverage result
    rasterizer.py      PathRasterizer protocol, check_mask, BuiltinPathRasterizer and its cache
  paint.py             box tree -> display list
  backends/
    text.py            TextBackend, TextGrid, Cell, to_ansi
    cellart.py         images as character-cell art
    raster.py          RGBA software rasterizer
    _borders.py        border styles, joins and rounded borders as masks
    _masks.py          intersection and difference of masks
    surface.py         Surface protocol and the adapter that drives it
  images/
    decoder.py         ImageDecoder protocol and selection (ADR 0019)
    frames.py          DecodedImage and ImageFrame
    png.py             PNG decoder and write_png
    gif.py             GIF decoder with all frames
    webp.py            WebP decoder: container, alpha, animation
    _vp8.py            lossy WebP (VP8 key frames, RFC 6386)
    _vp8_tables.py     its tables, from the RFC
    _vp8l.py           lossless WebP (VP8L, RFC 9649)
    jpeg.py            sequential and progressive JPEG decoder
    scale.py           deterministic integer image cropping and scaling
  terminal/            kitty, iTerm2 and sixel encoders (ADR 0017)
    grid.py            grid_to_terminal reserve-and-skip stream serializer
    kitty.py
    iterm2.py
    sixel.py
```

## Vector paths

`renderer.vector` (ADR 0022) draws anti-aliased shapes. `Path` is an immutable, hashable list of `M`/`L`/`Q`/`C`/`Z` segments (open subpaths allowed, quadratics kept); `PathBuilder` adds SVG endpoint arcs (turned into cubics, radii scaled up when too small, a zero radius is a line, equal endpoints draw nothing), and `Path.rect` (optionally rounded), `Path.ellipse` and `Path.polygon` build the common shapes. `Transform(a, b, c, d, e, f)` is the CSS `matrix()`; `@` multiplies (the right operand is applied first), `inverse()` returns `None` when singular. `Stroke(width, join, cap, miter_limit=4, dashes, dash_offset)` follows SVG 2. `DrawPath(path, transform, color, fill_rule="nonzero", stroke=None)` is the display list command; the transform maps path space to the page.

**Filling.** Curves are flattened in device space (tolerance 0.02 px, segment count from a formula and capped), edges are clipped to the mask rectangle (left and right of it they become vertical edges, which keeps the winding) and coordinates are rounded to a 1/256 pixel grid using only IEEE operations, so output is the same on every platform. A row is cut at the heights where an edge starts or ends. In a band where no two edges cross, coverage is exact: the fill rule is applied to the edges sorted by x and the area to the right of each edge is accumulated. A band with crossing edges (and a row with many vertices) is sampled at 16 sub-scanlines with exact horizontal coverage. Coverage is within 1/16 of exact; edges on a pixel boundary are sharp; shapes are not snapped.

**Strokes.** The outline is built in path space (so a non-uniform scale gives an elliptical pen) from convex pieces: a quad per flattened line, a wedge per corner (miter, bevel or round) and the caps. All pieces get one orientation and are filled `nonzero` together, so the union has no holes and a translucent stroke is blended once. Closed subpaths join and have no caps; a zero-length subpath gives a dot (round) or a square (square cap) and nothing for butt. Inside a curve every vertex is round, a real corner uses the join style (a curve end uses its true tangent). Dashes follow SVG 2 (an odd list is repeated, a negative value or a zero sum means a solid line, the offset may be negative, each subpath restarts, the first and last dash of a closed path are joined when both are on); only the part of the line inside the clip (grown by the stroke's reach) is dashed.

**Result and cache.** A rasterizer returns a `Mask`: a rectangle with, per row, `None` or runs `(x, length, coverage)` where the coverage is one number or a `bytes`. `Mask.from_bytes` accepts dense 8-bit rows. `BuiltinPathRasterizer` caches masks (8 MiB by default, LRU, shapes of at most 65,536 pixels and an eighth of the cache) under `(path, a, b, c, d, fractional e, fractional f, rule, stroke)`: the whole-pixel part of the translation is not in the key, so an icon repeated at other positions, or scrolled by whole pixels, is not computed again, and the fractional part is rounded to 1/256 (`subpixel=`) before drawing, so a cached mask is the same as a new one. The mask is cached before the clip is applied to it, cropped only when used.

**Limits.** Non-finite numbers draw nothing; device coordinates are clamped to ±2^30; at most 1,500,000 edges (`MAX_EDGES`; the stroker stops building pieces once they are full) and 3,000,000 edge-row units of work (`MAX_WORK`) per shape (rows after that are left empty, so the cost is bounded and linear in the segment count), 4096 segments per curve, 1024 dash values, 100,000 dashes (a stroke with more dashes in view than that is drawn solid, as is a dash list whose sum is past the float range). A miter limit above about 1.4e8 (infinity included) reaches no farther than that, the farthest a miter tip can be. The bounding box (grown by the stroke's reach) is tested against the clip before anything else, so a shape outside the clip costs one pass over its numbers.

**Replaceable.** `RasterBackend(..., path_rasterizer=...)` takes any object with `fill(path, transform, fill_rule, clip)` and `stroke(path, transform, stroke, clip)` returning a `Mask` (or `None` for nothing), where `transform` already includes the scroll offset and `clip` is `(x0, y0, x1, y1)` in whole device pixels. A wrong mask raises `PathRasterizerError`; an exception from a replacement is never hidden by a fallback. The backend reports before and after the call; the built-in one also reports from inside (`reports_progress`).

## Borders, corners and outlines

`paint` resolves the used radii (percentages of the border box, then the corner overlap factor of Backgrounds 3) and shrinks them for the padding and content boxes by the border and padding widths, never below zero. It puts them on `FillRect`, `DrawBorder`, `DrawImage` and `DrawTiledImage`; the raster backend draws the shapes. A square border that is solid in one colour is four rectangles, as before. Everything else is coverage masks: rectangles and rounded corners from the path rasterizer, dashes and dots as strokes, and sides that meet with another colour or style cut along the line from the outer to the inner corner, with coverages that add up so that nothing is blended twice. Shapes are built relative to their box, so equal boxes share the rasterizer's cache, and a large rounded rectangle only rasterizes its corners. The measured Chrome rules (dash and dot fitting, `double` bands, the two shades of `groove`, `ridge`, `inset` and `outset`, joins, and which rounded sides are dashed as on a square box) are written down in the docstring of `backends/_borders.py`. As in Chrome, a background clipped to a rounded border box stops half way under a border whose four sides are opaque and not dotted or dashed (a sixth of the way under `double`), so that none of it shows in the border's anti-aliased outer edge.

Outlines are `DrawBorder` commands emitted after the in-flow content of their stacking context and below its positioned boxes, inside the clips of their box's ancestors. They take no space. `outline-offset` cannot move an outline past the centre of its box, a rounded corner grows with the offset and width, and a square one stays square. `outline-style: auto` is Chrome's 2px ring, in the text colour when the colour is `auto`, as Chrome draws an author's `outline: auto`; `:focus-visible` never matches yet, so only an author rule shows it.

In collapsed tables `inset` is painted as `ridge` and `outset` as `groove`, and radii do not apply (CSS 2.2 §17.6.2.1).

## Gradients, shadows and clipped text

**Gradients.** `paint` resolves a computed gradient for its tile (`_gradient_geometry.py`): the gradient line, extent keywords, "magic" corners, stop fixup, hints, the interpolation space and degenerate shapes. A gradient has no natural size, so it takes the positioning area's and then follows every `background-*` longhand as an image does. The raster backend colours each pixel at its centre (`backends/_gradients.py`); a gradient along an axis costs one row or column, others read a ramp built for the range of offsets that shows, and a tile is computed once per gradient and size. The measured Chrome rules are in the docstring of `_gradient_geometry.py`.

**Shadows.** The measured Chrome rules (the Gaussian and its cap of 128px, the spread radius rule, what text shadows cover) are in the docstring of `backends/_shadows.py`. Blur is separable, on rows packed into big integers; a wide blur is computed at a reduced size; a box is shrunk to its corners before it is blurred, so cost grows with the blur and the corners, not the area; masks are cached by shape. One `draw` call composites at most 60 million shadow pixels, and at most 32 shadows of a box or a text are painted.

**Clipped text.** `background-clip: text` paints the background where the glyphs and decoration lines of the box and its in-flow descendants are, floats and positioned boxes left out, inside the border box. Glyphs are filled with `-webkit-text-fill-color`, and a decoration in `currentcolor` follows it. In text mode transparent text on such a background takes the middle colour of its first gradient, else `background-color`, else (an image) the terminal's own colour.

## Layers: rounded clips, opacity groups and transforms

Step 6d-2c ([ADR 0025](../adr/0025-clips-with-radii-and-opacity-groups-in-the-display-list.md)). The rules were measured on Google Chrome 158.0.8127.107 with headless screenshots, and are written where the code is (`paint._overflow_clip`, `layout/position.overflow_clip_edge`, `backends/raster.py`).

- **Rounded clips.** A box with `overflow` other than `visible` on both axes and a `border-radius` clips its in-flow children, floats and positioned descendants (whose containing-block chain passes through it, innermost 64 owners) to its padding box with the inner radii: each radius less the border next to it. A clip of one axis is not rounded, as in Chrome (`overflow-x: clip` with a visible y shows the child at the very corner). The `PushClip` carries the radii; the raster backend draws inside as for a square clip and puts back, at the `PopClip`, the pixels the curve leaves out, so only corners cost anything and clips nest. Anything drawn is cut: images, gradients, borders and text, anti-aliased.
- **`overflow-clip-margin`** grows the clip of an `overflow: clip` axis from the box it names (`padding-box` by default, `content-box`, `border-box`); `hidden`, `scroll` and `auto` ignore it. The radii grow with it by CSS Backgrounds 3 §6.1: a radius greater than the margin by the margin, a smaller one by less (10px grown by 30px is about 31px), and a square corner stays square.
- **Group opacity.** An element with `0 < opacity < 1` makes a stacking context whose commands (background, borders, shadows, text, floats, and positioned and stacking descendants of any `z-index`, outlines) are between a `PushGroup(opacity)` and a `PopGroup`; groups nest and multiply. `opacity: 1` is as before and `opacity: 0` is still laid out and not painted.
- **How a group is drawn.** The backend measures every group's bounds with one pass over the list (text counted as the widest line it could be), so a layer is as large as its bounds, the clip and the buffer leave, and is blended with the integer arithmetic of `_blend_pixels` (runs of one colour at a time, remembered per pair of colours). A group of one simple command, or of text and lines in one colour, has no layer: its alpha is multiplied into the colours, with the same pixels as a layer (a test turns the shortcut off to check), and a chain of groups with nothing else between them is one group. All layers alive at once are held to 24M pixels (`LAYER_BUDGET`); a group past it is drawn faded command by command, where images, gradients and paths stay unfaded.
- **Text mode** keeps its rule: `opacity: 0` hides, other values draw as is, and rounded clips are square clips.

### Transforms

Step 6d-2c-2 ([ADR 0026](../adr/0026-transforms-as-matrices-in-the-display-list.md)). `transform`, `translate`, `rotate`, `scale`, `transform-origin` and `transform-box` are drawn; layout does not change. The rules measured on Chrome 158 are in the docstrings of `renderer/_transforms.py` and `backends/_transform.py`.

- **The matrix** is `ctm` of CSS Transforms 2. Percentages resolve against the reference box. 3D functions and axes are computed in 3D and flattened.
- **Boxes.** Non-replaced inline boxes, columns and column groups are not transformed. On any other box each of the four properties other than `none` makes a stacking context and a containing block for absolute and fixed descendants. A table row, row group or cell paints its own background and borders inside its stacking context, so they move (and fade with `opacity`) with it.
- **Painting.** The commands sit between `PushTransform` and `PopTransform`, inside the box's opacity group; clips of ancestors stay outside. A positioned descendant that escapes an `overflow` box does not escape a transformed one, which is its containing block.
- **Raster.** A whole-pixel translation gives the pixels of `position: relative` with the same offset, with no layer. An axis-aligned positive scale maps coordinates, so boxes, borders, images and gradients stay sharp. Everything else (rotation, skew, flips, fractions of a pixel, which Chrome does not snap, and text under a scale) is drawn into a layer and resampled with bilinear sampling.
- **Matrices without an inverse** paint nothing, as does a box turned away with `backface-visibility: hidden`.
- **Gaps.** No `perspective`, `transform-style: preserve-3d` or 3D sorting, and `backface-visibility` is judged per element only. `offset` properties are not supported. Fractional edges of scaled boxes are snapped where Chrome anti-aliases them, and resampled edges (text above all) are softer than Chrome's. Scrollable overflow (`content_size`, `--full-page`) ignores transforms, where Chrome uses the transformed bounds. Resampled layers past `TRANSFORM_BUDGET` pixels in one draw are left out. In the collapsed border model the background of a faded or transformed row does not reach under its borders.


## Inline text

- **Line height and baselines.** A line starts from the block's strut: the font's ascent and descent with half the leading on each side. Each inline box adds its own such box, each atomic inline its margin box. When every item is on the baseline that is the whole rule, and no more work is done. Otherwise `vertical-align` shifts each box against its parent box or the strut (`sub` and `super` by a part of the parent's font size, `middle` by the parent's x-height, `text-top` and `text-bottom` to the parent's content area, lengths and percentages upwards), shifts add up through nests, and a `top` or `bottom` box is taken out with what it holds, sized as a group, and placed against the finished line. So fragments and inline boxes each have their own `baseline`; `LineBox.baseline` is still the strut's, and is what a block gives to flex, grid and table rows. An underline stays at the baseline of the box that sets it.
- **Spacing.** `letter-spacing` follows every cluster and `word-spacing` every space and no-break space, both snapped by the measurer. Inline layout, intrinsic sizes and control sizes share `layout/text.py`, and `DrawText.letter_spacing` carries the letter part to a `Surface` (PDF's `Tc`); word spacing is already in the fragment positions.
- **Ellipsis and clamping** change painting only. Layout keeps its fragments, and `LineBox.ellipsis` records what may be cut, with the style and the edges of the box. `_ellipsis.painted_fragments` turns that into what is painted, for the display list and the text backend alike (`...` with `ascii=True`). `-webkit-line-clamp` counts lines through the in-flow blocks, ends the automatic height below the last one and marks it; the lines after it are still laid out and painted.
- **`text-wrap: balance`** breaks a block of 2 to 6 lines without floats a second time, each part between forced breaks into as many lines as before, with the least sum of squared space left over. That is what Chrome 158 does for 2 to 4 lines; a plain search for the narrowest width gives other breaks. A tie takes the longest last line (331 of 348 cases as in Chrome).

## Counters

- **Where.** `_counters.py` holds the counters while `build_box_tree` walks the document in tree order (CSS Lists 3 §4), `_counter_styles.py` formats them (CSS Counter Styles 3 §6, as data in `_counter_style_data.py`, transcribed from the spec's `@counter-style` rules), and the walk in `boxes.py` calls them: an element's `counter-reset`, then `counter-increment`, then `counter-set` run when it is entered, `::before` and `::after` do the same as children of their element, and `display: none` elements and `display: contents` elements (no box, so no effect, CSS Lists 3 §4.5) do nothing. `visibility: hidden` ones count. Each element opens a *frame* that closes after its `::after`; the walk stays iterative and costs one `dict` lookup per element for the counter effects of its style (cached per computed style), so a page with no counters pays almost nothing. A `counters()` call costs the nesting depth of the counter.
- **`list-item`.** It is an ordinary counter. A list item that does not name `list-item` in `counter-increment` increments it as if `list-item 1` (or `-1` when reversed) were appended; `<ol start>`, `reversed` and `<li value>` arrive as presentational hints (`counter-reset`/`counter-set`), and the marker reads the counter. A `reversed(list-item)` without a value starts one above the number of `li` children.
- **Values** are 32-bit. A set or a reset is clamped; an increment that would pass the limit leaves the value as it was (Chrome).
- **Scope, and where Chrome is followed.** A counter lives in the frame of its element's parent: the element, its later siblings and their descendants see it, and a reset by a later sibling replaces it. Chrome departs from the literal text of CSS Lists 3 in two cases, and so do we (the numbers are from Chrome 158): a reset that finds a counter of the same name in scope makes a nested counter that ends with its element, so its later siblings count on in the outer one (`div{counter-reset:r}` with `<div><span/><div><span/></div><span/></div>` writes `1`, `1-1`, `2` where the text gives `1-2` at the end); and a counter that only `counter()` made (nobody reset or incremented it) is replaced, not nested, by a later reset.
- **Counter styles.** `format_counter(value, style)` follows §3: the range (`auto` by system), the negative sign, `pad`, and the `fallback` chain, ending at `decimal`. An unknown name is `decimal`, `none` is empty. A marker adds the style's suffix (`". "` by default, `" "` for the bullets, `"、"` for the CJK ones). `list-style-type: "<string>"` is the string. The Chinese, Japanese, Korean and Ethiopic long forms of §7 are not implemented and use `cjk-decimal`, which is their own fallback.
- **Text mode** with `ascii=True` (`CellMeasurer.ascii`, which keeps the layout cache apart) writes a counter whose text is not ASCII in `decimal`, and the bullets as `*`, `o`, `+`, `v` and `>`.
- **`::marker { content }`** other than `normal` replaces the generated marker text, `counter()` and `counters()` included.

## Aspect ratio, stretch and sizing keywords

- **`aspect-ratio` (Box Sizing 4 §5, `layout/_ratio.py`).** The ratio relates the `box-sizing` box. A definite height with `width: auto` gives the width, and the other way round; with both `auto`, `min-height` and `max-height` become the min and max of the width. An `auto` height is the ratio height as a floor when `min-height` is `auto` and `overflow-y` is `visible`, so the box still grows with its content, and a hard height otherwise. A zero or infinite ratio transfers nothing, and every size is capped at 2^25 px. It applies to blocks, floats, inline-blocks, absolutely positioned boxes (a definite height, or `top` and `bottom` both set), flex items (base size from the cross size, or from the stretched container), grid items (no `normal` stretch of the height) and intrinsic contributions; replaced boxes fold the style ratio into `ReplacedBox.natural` (`auto && <ratio>` keeps a natural one), and an `<img>` with no image and no alt but a ratio is a ratio-only replaced box. Table parts and inline boxes ignore it. In text mode the derived height goes through `snap_block`.
- **`stretch` and `-webkit-fill-available` (Sizing 4 §6.1).** Both are accepted by `width`, `height`, the four `min-`/`max-` ones, `flex-basis` and their logical twins, kept as written (`-moz-available` and `fit-content(<length>)` stay invalid). `boxes.py` rewrites a stretched size in the computed style it hands to layout (`_stretch_style`) to a percentage of the containing block less the margin (plus the padding and borders for `content-box`, plus the insets of an absolutely positioned box), so every layout mode resolves it as it resolves `width: <percentage>`: against the containing block, the grid area or the flex container. A block-axis size with an indefinite containing block behaves as `auto`, as a percentage does. A margin that collapses with the parent's counts as none. Track sizing treats a stretched size as `auto`.
- **Sizing keywords on flex and grid items.** `min-content`, `max-content` and `fit-content` in `width`, `min-width` and `max-width` of flex and grid items resolve through the intrinsic sizes of the item (`_resolve_size_kw_or_len`), before the flex base and hypothetical sizes and the grid track contributions clamp them. In the block axis they behave as `auto`.

## Progress and cancellation

`Page(..., progress=)` reports what it does ([ADR 0020](../adr/0020-progress-reports-and-cancellation.md)), and passes the callback on to `css.document_stylesheets`.

| Work | Covers | Unit of the steps |
| --- | --- | --- |
| `style` | building the resolver and the box tree | elements |
| `layout` | `layout_block_tree` | block boxes, once each |
| `paint` | the display list; the raster drawing (`Page.paint`); the text drawing (`TextBackend.render`) | boxes; commands (with a total); boxes |
| `fetch` | the loader call for an image, none for `data:` | none |
| `decode-image` | everything after the fetch | what the decoder reports |

Images are nested in the `style` or `paint` work that needed them. A cached layout or display list sends nothing; drawing on a raster target is not cached. After a callback raised, the same method can be called again: finished images stay cached, and nothing half done is kept. A `Page` is not for two threads at once, with or without progress.

Silence longer than half a second remains possible:

- in a loader, a user's decoder that does not report, or one call into C (`zlib`);
- while `StyleResolver` indexes very large sheets;
- while one line is finished: an unwrapped line of 500 kB takes about 0.6 s;
- during a full collection of Python's garbage collector, which took up to 0.8 s on pages of 50,000 elements and on 2 MB of text, and gave gaps of up to 1.2 s. The engine does not change the collector's settings;
- in text mode, while one image is drawn on very few character rows.

## Current state

Steps 1a, 1b, 1c, 1d, 2a, 2b, 2c, 3, 4, and 5 are implemented (`geometry.py`, `fonts/metrics.py`, `fonts/bitmap.py` with Spleen 2.3.0 `.bdf.gz` data, `boxes.py`, `_stacking.py`, `layout/text.py`, `layout/intrinsic.py`, `layout/float.py`, `layout/position.py`, `layout/flex.py`, `layout/table.py`, `layout/grid.py`, `layout/inline.py`, `layout/replaced.py`, `layout/block.py`, `display_list.py` including `DrawTiledImage`, `paint.py`, `page.py`, `backends/text.py`, `backends/cellart.py`, `backends/raster.py`, `images/decoder.py`, `images/frames.py`, `images/png.py`, `images/jpeg.py`, `images/gif.py`, `images/webp.py`, `images/_vp8.py`, `images/_vp8l.py`, `images/scale.py`, `terminal/kitty.py`, `terminal/iterm2.py`, `terminal/sixel.py`, `terminal/grid.py`); `backends/surface.py` remains scaffolded with docstrings only. `tests/test_dependencies.py` checks that `renderer` imports nothing outside the standard library, `css`, `dom` and `utils`.

## Roadmap

Since css step 11e, quirks mode drops quirky margins (default margins from the user-agent sheet, which `ComputedStyle` records) where they collapse up to the start of `body` or a cell, or down to the end of a cell; see css.md, "Open questions". Since css step 11d: percentage heights on the root resolve against the viewport height; an element with a computed `opacity` of 0 and its descendants are laid out and not painted (other opacities are drawn as groups since step 6d-2c), and an `html` with it has no canvas background either; block alignment follows the parent's computed `-webkit-` `text-align`; and in quirks mode percentage heights look past `auto` ancestors and `html` and `body` fill the viewport (`layout_block_tree(quirks=True)`). A percentage height in a table cell resolves only when the cell has a length or the table a height, as in Chrome. The 12px font has no dashes, curly quotes or ellipsis, so `fonts/bitmap.py` fills them in from its plainer glyphs. A box whose margins collapse through it has its top edge where its end margin is left out (CSS 2.2 §8.3.1), and a float waits only for margins that collapse with its parent's, as in Chrome (`tests/renderer/test_collapsing_edges.py`). Known gaps: the end margin of an empty box that cleared a float, where Chrome counts it from the box's own start margin; a float inside an inline element, which does not wait for a later margin; a nested percentage height in a stretched flex item or a grid item, and the preferred width of a float that holds a float beside a block (we add the two).

1. A headless "render a simple page" milestone, as text and as pixels.
   - 1a. ~~Box tree, block and inline layout through the `TextMeasurer` protocol, `CellMeasurer`, and `TextBackend` with plain text, styled cells, lynx-style link references and `to_ansi`.~~ Done (`renderer/__init__.py`, `renderer/geometry.py`, `renderer/fonts/metrics.py`, `renderer/boxes.py`, `renderer/layout/text.py`, `renderer/layout/inline.py`, `renderer/layout/block.py`, `renderer/page.py`, `renderer/backends/text.py`, `utils/url.py`, `tests/renderer/*`, `tests/utils/test_url.py`).
   - 1b. ~~Display list, paint (backgrounds, solid borders, text runs, text decorations), the bundled Spleen bitmap font ([ADR 0016](../adr/0016-renderer-bitmap-font-first.md)), `RasterBackend` and `write_png`.~~ Done (`renderer/fonts/bitmap.py`, `renderer/fonts/data/spleen-*.bdf.gz`, `renderer/display_list.py`, `renderer/paint.py`, `renderer/backends/raster.py`, `renderer/images/png.py`, `tools/render.py`, `tests/renderer/test_bitmap_font.py`, `tests/renderer/test_display_list.py`, `tests/renderer/test_raster.py`, `tests/renderer/test_png.py`).
   - 1c. ~~The PNG decoder, `<img>` as a replaced element (loader callback, `width`/`height` attributes, CSS sizes, alt text fallback), scaled `draw_image` in the raster backend, and images as cell art in text mode (half blocks, quadrants, sextants, braille, ASCII ramp, dithering).~~ Done (`renderer/images/__init__.py`, `renderer/images/png.py`, `renderer/layout/replaced.py`, `renderer/backends/cellart.py`, `renderer/display_list.py`, `renderer/paint.py`, `renderer/page.py`, `renderer/backends/raster.py`, `renderer/backends/text.py`, `tests/renderer/test_png.py`, `tests/renderer/test_images.py`, `tests/renderer/test_cellart.py`, `tests/renderer/test_adversarial.py`).
   - 1d. ~~`renderer.terminal`: the kitty, iTerm2 and sixel encoders, and image placements reported by `TextBackend` ([ADR 0017](../adr/0017-terminal-output-in-renderer.md)).~~ Done (`renderer/images/scale.py`, `renderer/backends/raster.py`, `renderer/backends/text.py`, `renderer/terminal/__init__.py`, `renderer/terminal/kitty.py`, `renderer/terminal/iterm2.py`, `renderer/terminal/sixel.py`, `renderer/terminal/grid.py`, `tools/render.py`, `tools/bench_render.py`, `tests/renderer/test_images.py`, `tests/renderer/test_terminal.py`, `tests/renderer/test_adversarial.py`).
2. Layout beyond normal flow. Floats, inline-blocks and flex items all need intrinsic sizes, so 2a builds them once for every later step.
   - 2a. ~~Intrinsic sizes (min-content and max-content contributions) as a reusable layout service; `inline-block` with shrink-to-fit width and its baseline; block formatting contexts (`flow-root`, `overflow` other than `visible`/`clip`, `display: inline-block`) which stop margin collapsing through them; `overflow` clipping in both backends; `background-image` painting for `url()` images (`background-repeat`, `background-position`, `background-size`, `background-origin`, `background-clip`, multiple layers).~~ Done (`renderer/__init__.py`, `renderer/boxes.py`, `renderer/layout/intrinsic.py`, `renderer/layout/block.py`, `renderer/layout/inline.py`, `renderer/layout/replaced.py`, `renderer/display_list.py`, `renderer/paint.py`, `renderer/page.py`, `renderer/backends/raster.py`, `renderer/backends/text.py`, `tests/renderer/test_intrinsic.py`, `tests/renderer/test_block.py`, `tests/renderer/test_inline_block.py`, `tests/renderer/test_overflow_clip.py`, `tests/renderer/test_background_images.py`, `tests/renderer/test_adversarial.py`).
   - 2b. ~~Floats and `clear`, with line boxes shortened around floats and the float placement rules of CSS 2.2 §9.5.1. Includes `<img align=left|right>` and `<table align>`, which already compute to floats, and the HTML "align descendants" rule for `<center>` and `<div align>`.~~ Done (`css/data/default_css/html.css`, `renderer/boxes.py`, `renderer/layout/float.py`, `renderer/layout/block.py`, `renderer/layout/inline.py`, `renderer/layout/intrinsic.py`, `renderer/paint.py`, `renderer/page.py`, `renderer/backends/text.py`, `tests/renderer/test_floats.py`, `tests/renderer/test_align_descendants.py`, `tests/renderer/test_adversarial.py`).
   - 2c. ~~Positioning: `relative`, `absolute`, `fixed` and `sticky` (sticky as relative to the initial scroll position in headless output), `inset` with auto rules (CSS 2.2 §10.3.7 and §10.6.4), stacking contexts and `z-index` paint order (CSS 2.2 Appendix E), and how text mode shows overlapping boxes (see Open questions).~~ Done (`css/properties.py`, `css/cascade.py`, `renderer/page.py`, `renderer/boxes.py`, `renderer/_stacking.py`, `renderer/layout/position.py`, `renderer/layout/block.py`, `renderer/layout/inline.py`, `renderer/layout/intrinsic.py`, `renderer/paint.py`, `renderer/backends/text.py`, `tools/render.py`, `tools/bench_render.py`, `tests/css/test_computed_style.py`, `tests/renderer/test_position.py`, `tests/renderer/test_adversarial.py`).
3. ~~Flexbox (CSS Flexbox 1): single and multi-line, `flex-basis`/`grow`/`shrink` resolution, `order`, Box Alignment in flex, `gap`, and `inline-flex`.~~ Done (`css/properties.py`, `css/cascade.py`, `renderer/boxes.py`, `renderer/_stacking.py`, `renderer/layout/flex.py`, `renderer/layout/block.py`, `renderer/layout/intrinsic.py`, `renderer/layout/position.py`, `renderer/paint.py`, `renderer/backends/text.py`, `tools/bench_render.py`, `tests/css/test_computed_style.py`, `tests/renderer/test_flex.py`, `tests/renderer/test_adversarial.py`).
4. ~~Tables (CSS 2.2 §17 and CSS Tables 3 where it settles behaviour): anonymous table objects, the table grid with `colspan`/`rowspan`, automatic and fixed table layout, `border-collapse` and `border-spacing`, captions, row and cell `vertical-align`, `<col>`/`<colgroup>` widths, and borders drawn with box-drawing characters in text mode. Presentational attributes already reach CSS (ADR 0018).~~ Done (`renderer/boxes.py`, `renderer/layout/table.py`, `renderer/layout/block.py`, `renderer/layout/intrinsic.py`, `renderer/layout/position.py`, `renderer/paint.py`, `renderer/backends/text.py`, `tools/bench_render.py`, `tests/renderer/test_tables.py`, `tests/renderer/test_align_descendants.py`, `tests/renderer/test_adversarial.py`).
5. ~~Grid (CSS Grid 2): explicit and implicit tracks, line placement, auto-placement, `fr` sizing, `minmax()`/`fit-content()`/`repeat()`, alignment, `gap`, and subgrid last.~~ Done (auto-placement never fails: past the 10,000-track limit items overlap at the last position that fits; an indefinite `min-height`/`min-width` takes part in `fr` expansion and `auto` stretching, and `max-height`/`max-width` caps the maximize step; `renderer/boxes.py`, `renderer/_stacking.py`, `renderer/layout/grid.py`, `renderer/layout/block.py`, `renderer/layout/intrinsic.py`, `renderer/layout/position.py`, `renderer/paint.py`, `renderer/backends/text.py`, `tools/bench_render.py`, `tests/renderer/test_grid.py`, `tests/renderer/test_adversarial.py`).
6. Images and fonts. These can move earlier whenever better-looking PNGs matter more than layout coverage.
   - 6a. ~~User-supplied image decoders ([ADR 0019](../adr/0019-replaceable-components-and-image-decoders.md)): the `ImageDecoder` protocol with PNG moved onto it, `Resource` loader results and `Page.image_errors`.~~ Done (`utils/resource.py`, `renderer/images/decoder.py`, `renderer/images/__init__.py`, `renderer/page.py`, `css/stylesheet.py`, `css/protocols.py`, `tests/renderer/test_image_decoders.py`, `tests/utils/test_resource.py`, `tests/css/test_import.py`).
   - 6b. ~~A baseline JPEG decoder, designed so progressive JPEG can follow.~~ Done (`renderer/images/jpeg.py`, `renderer/images/decoder.py`, `renderer/images/__init__.py`, `renderer/__init__.py`, `tools/bench_render.py`, `tests/renderer/test_jpeg.py`, `tests/renderer/test_adversarial.py`, `tests/renderer/data/jpeg/`).
   - 6b-2. ~~Progressive JPEG (SOF2) in the same decoder: scans accumulate coefficients, then the inverse transform, upsampling, colour and orientation stages of 6b are reused.~~ Done (`renderer/images/jpeg.py`, `tools/bench_render.py`, `tests/renderer/test_jpeg.py`, `tests/renderer/test_adversarial.py`, `tests/renderer/data/jpeg/`).
   - 6c. ~~A GIF decoder with all frames.~~ Done (`renderer/images/gif.py`, `renderer/images/frames.py`, `renderer/images/decoder.py`, `renderer/images/__init__.py`, `renderer/__init__.py`, `tools/bench_render.py`, `tests/renderer/test_gif.py`, `tests/renderer/test_adversarial.py`, `tests/renderer/data/gif/`, `tests/test_public_api.py`).
   - 6c-2. ~~Form controls, still: text inputs, `<textarea>`, buttons, `<select>`, checkboxes and radio buttons as boxes with their browser default styles, intrinsic sizes, values, placeholders and checked states, in raster and text mode, plus glyphs for list markers that the bitmap font lacks. Editing, focus and clicking come later with `ui`.~~ Done (`css/data/default_css/html.css`, `renderer/forms.py`, `renderer/widgets.py`, `renderer/layout/control.py`, `renderer/boxes.py`, `renderer/layout/block.py`, `renderer/layout/intrinsic.py`, `renderer/page.py`, `renderer/fonts/bitmap.py`, `tests/renderer/test_forms.py`, `tests/css/test_default_stylesheet.py`).
   - 6c-3. ~~The remaining controls: `<input>` types `file`, `range` and `color`, `<progress>`, `<meter>`, and the `<legend>` of a `<fieldset>` on its border.~~ Done (`css/data/default_css/html.css`, `utils/microsyntax.py`, `renderer/forms.py`, `renderer/widgets.py`, `renderer/layout/control.py`, `renderer/layout/fieldset.py`, `renderer/boxes.py`, `renderer/layout/block.py`, `renderer/layout/flex.py`, `renderer/layout/grid.py`, `renderer/layout/intrinsic.py`, `renderer/paint.py`, `tests/renderer/test_forms.py`, `tests/renderer/test_fieldset.py`, `tests/utils/test_microsyntax.py`, `tests/css/test_default_stylesheet.py`).
   - 6c-3b. ~~Progress reports and cancellation ([ADR 0020](../adr/0020-progress-reports-and-cancellation.md)) in `utils`, `dom`, `css` and `renderer`, with `ProgressLog` and `tools/render.py --progress`, after `css` step 11e. Steps after it report their own slow work.~~ Done (`utils/progress.py`, `dom/html/treebuilder.py`, `css/tokenizer.py`, `css/parser.py`, `css/stylesheet.py`, `css/document.py`, `renderer/page.py`, `renderer/boxes.py`, `renderer/paint.py`, `renderer/layout/block.py`, `renderer/layout/inline.py`, `renderer/layout/intrinsic.py`, `renderer/layout/position.py`, `renderer/backends/raster.py`, `renderer/backends/text.py`, `renderer/backends/cellart.py`, `renderer/images/decoder.py`, `renderer/images/png.py`, `renderer/images/jpeg.py`, `renderer/images/gif.py`, `renderer/images/scale.py`, `tools/render.py`, `tests/conftest.py`, `tests/utils/test_progress.py`, `tests/dom/test_progress.py`, `tests/css/test_progress.py`, `tests/renderer/test_progress.py`, `tests/test_render_tool.py`, `tests/test_public_api.py`, `tests/test_dependencies.py`).
   - 6c-3c. ~~Responsive images: `srcset` and `sizes` on `<img>`, `<picture>` with `<source media type>`, choosing by viewport and device pixel ratio and only among types that have a decoder, and the natural size of an SVG image (`width`, `height`, `viewBox`) for layout, even before 6e can paint it. Many pages give their pictures only in `srcset`.~~ Done (`css/media.py`, `renderer/_sources.py`, `renderer/_svg.py`, `renderer/__init__.py`, `renderer/geometry.py`, `renderer/boxes.py`, `renderer/page.py`, `renderer/paint.py`, `renderer/backends/text.py`, `renderer/layout/replaced.py`, `renderer/layout/intrinsic.py`, `renderer/layout/flex.py`, `renderer/layout/grid.py`, `renderer/layout/position.py`, `tests/renderer/test_image_sources.py`, `tests/renderer/test_natural_size.py`, `tests/renderer/test_progress.py`, `tests/renderer/test_grid.py`).
   - 6c-3d. ~~A pure Python WebP decoder: lossy (VP8), lossless (VP8L) and the extended container (VP8X) with alpha, replaceable like the other decoders (ADR 0019), with both pixel limits checked before decoding and progress reports (ADR 0020).~~ Done (`renderer/images/webp.py`, `renderer/images/_vp8.py`, `renderer/images/_vp8_tables.py`, `renderer/images/_vp8l.py`, `renderer/images/decoder.py`, `renderer/images/__init__.py`, `renderer/__init__.py`, `tools/bench_render.py`, `tools/data/webp/`, `tests/renderer/test_webp.py`, `tests/renderer/test_adversarial.py`, `tests/renderer/test_progress.py`, `tests/renderer/test_image_sources.py`, `tests/renderer/test_background_images.py`, `tests/renderer/data/webp/`, `THIRD_PARTY_NOTICES`). The first frame of an animation only.
   - 6c-4. ~~Inline text CSS that real pages use: `vertical-align`, `letter-spacing` and `word-spacing`, the split `white-space` (`white-space-collapse`, `text-wrap`), `text-overflow` and line clamping, in `css` and `renderer`.~~ Done (`css/properties.py`, `css/cascade.py`, `css/serialize.py`, `css/data/default_css/html.css`, `renderer/_ellipsis.py`, `renderer/boxes.py`, `renderer/paint.py`, `renderer/display_list.py`, `renderer/layout/inline.py`, `renderer/layout/block.py`, `renderer/layout/text.py`, `renderer/layout/intrinsic.py`, `renderer/layout/control.py`, `renderer/backends/raster.py`, `renderer/backends/text.py`, `renderer/fonts/metrics.py`, `renderer/fonts/bitmap.py`, `tests/css/test_inline_text_properties.py`, `tests/renderer/test_inline_css.py`, `tests/renderer/test_progress.py`). See "Inline text".
   - 6c-4b. ~~Sizing and generated content: `aspect-ratio`, `stretch`, the intrinsic keywords in `min-width` of flex and grid items, and `counter()` in `content`.~~ Done (`renderer/_counters.py`, `_counter_styles.py`, `layout/_ratio.py`, `boxes.py`, `layout/block.py`, `position.py`, `flex.py`, `grid.py`, `intrinsic.py`; `css/properties.py` for the two keywords). `@counter-style`, `symbols()`, images in `content`, `calc-size()`, `interpolate-size` and `contain-intrinsic-size` stay out; see "Step 6c-4b gaps".
   - 6d. ~~An anti-aliased path filler, the base for rounded corners, SVG and TrueType glyphs: paths of lines and curves, both fill rules, strokes (joins, caps, dashes), affine transforms and a `DrawPath` display list command. The filler is replaceable under the ADR 0019 rule.~~ Done ([ADR 0022](../adr/0022-vector-paths-and-replaceable-path-rasterizer.md); `renderer/vector/` (`path.py`, `transform.py`, `fill.py`, `stroke.py`, `mask.py`, `rasterizer.py`), `display_list.py`, `backends/raster.py`; tests in `tests/renderer/test_vector.py` and the raster, display list, progress and adversarial files). `Page` does not emit `DrawPath` yet. See "Vector paths" and "Step 6d gaps".
   - 6d-2a. ~~Painting with the path filler, first part: all border styles as Chrome draws them, joins of sides that differ, `border-radius` (backgrounds, borders, replaced content) and outlines ([ADR 0023](../adr/0023-semantic-borders-radii-and-outlines-in-the-display-list.md)).~~ Done (`renderer/backends/_borders.py`, `_masks.py`, `raster.py`, `renderer/display_list.py`, `renderer/geometry.py`, `renderer/paint.py`, `tools/bench_render.py`, `tests/renderer/test_borders.py`, `test_raster.py`, `test_progress.py`, `test_adversarial.py`). See "Borders, corners and outlines".
   - 6d-2b. ~~Gradients as background images, `box-shadow`, `text-shadow`, and `background-clip: text` with `-webkit-text-fill-color` ([ADR 0024](../adr/0024-gradients-shadows-and-text-clips-in-the-display-list.md)).~~ Done (`renderer/_gradient_geometry.py`, `backends/_gradients.py`, `_shadows.py`, `_effects.py`, `raster.py`, `text.py`, `renderer/display_list.py`, `renderer/paint.py`, `renderer/__init__.py`, `css/properties.py`, `css/values.py`, `tools/bench_render.py`, `tests/renderer/test_effects.py`, `test_adversarial.py`, `test_progress.py`, `tests/css/test_text_fill_color.py`). See "Gradients, shadows and clipped text".
   - 6d-2c. ~~Layers: group `opacity` and clipping children by the rounded `overflow` box ([ADR 0025](../adr/0025-clips-with-radii-and-opacity-groups-in-the-display-list.md)), with the review fixes of 6d-2b (transition hints cut into stops as Chrome does, no cap on the number of shadows, text and box shadow lookups cached per style, a thin huge conic tile computed once).~~ Done (`renderer/display_list.py`, `renderer/paint.py`, `renderer/geometry.py`, `renderer/layout/position.py`, `renderer/_gradient_geometry.py`, `backends/raster.py`, `backends/_gradients.py`, `renderer/__init__.py`, `tools/bench_render.py`, `tests/renderer/test_layers.py`, `test_effects.py`, `test_adversarial.py`). See "Layers: rounded clips and opacity groups".
   - 6d-2c-2. ~~2D `transform`, `translate`, `rotate`, `scale`, `transform-origin` and `transform-box` in the raster and text backends, with the fixes from the 6d-2c review (corner-only rounded clips, overlap test for opacity fast path, opacity on table parts, boxes escaping clips inside groups).~~ Done ([ADR 0026](../adr/0026-transforms-as-matrices-in-the-display-list.md); `renderer/_transforms.py`, `renderer/_stacking.py`, `renderer/paint.py`, `renderer/display_list.py`, `renderer/boxes.py`, `renderer/layout/block.py`, `renderer/layout/position.py`, `backends/_transform.py`, `backends/raster.py`, `backends/text.py`, `tests/renderer/test_transforms.py`). See "Layers: rounded clips, opacity groups and transforms". Container queries (`css` step 11c) follow.
   - 6d-2d. Images in `list-style-image` and `content`, `url()` and gradients: neither is drawn at all today.
   - 6e. Inline `<svg>`: sizing, `viewBox` and `preserveAspectRatio`, the basic shapes, `<path>`, `<g>`, `<defs>`, `<symbol>`, `<use>`, `transform`, and `fill`, `stroke` and the related properties through the cascade, with SVG presentation attributes. Text mode shows the `aria-label` or `<title>`.
   - 6f. SVG files in `<img>`, `background-image` and `data:` URLs: an XML parser front end, isolated from the page, with no scripts and no external loads, and replaceable by the user.
   - 6g. A pure Python TrueType parser, drawing glyphs with the path filler of 6d (ADR 0016 point 5).
   - 6h. Font matching and `@font-face`, with fonts replaceable by the user under the ADR 0019 rule.
   - 6i. The rest of common SVG: gradients, `clip-path`, group opacity and `<text>` (needs 6g and 6h). Filters, animation and `foreignObject` are not planned; masks and patterns wait until real pages need them.
   - 6j. Still video: `<video>` as a replaced element, `poster`, `<source>` selection by what the supplied decoders can play, and a `VideoDecoder` protocol (open a source, then ask for the frame at a given time) under the ADR 0019 rule. No video decoder is built in, so having none is the normal case: the `poster` or an empty box is drawn and nothing is reported, while a supplied decoder's failure is. Without a `poster` the first frame is drawn, with an option for another time. Playback, controls and audio come later with `ui`.
7. Hit testing and incremental re-layout for `ui`.

## Consumers outside the browser

The planned sibling projects in [../architecture.md](../architecture.md#planned-sibling-projects) use the renderer headlessly. The HTML to PDF generator consumes the display list with its own PDF writer and needs layout fragmentation into pages, so the display list must stay a documented, backend-independent interface ([ADR 0006](../adr/0006-renderer-display-list-and-output-backends.md)) and text runs must carry enough font information to embed fonts. The above-the-fold CSS generator needs the border box of each element after layout. The website thumbnail generator needs `RasterBackend`, the PNG writer and image downscaling.

## Open questions

- **Values that `css` accepts since its step 11a and that are not drawn.** `text-decoration-skip-ink` (lines cross descenders), `text-underline-position`, and a `from-font` thickness (drawn as `auto`). Of `image-set()`, only a chosen `url()` in `background-image` is drawn, at one image pixel per CSS pixel times its resolution: and images in `content` and `list-style-image` are not drawn at all. A block with `text-decoration` and text directly inside it emits each line twice, at the same place (older than step 11a).
- ~~**Fonts without native dependencies.**~~ Decided in [ADR 0016](../adr/0016-renderer-bitmap-font-first.md): a `TextMeasurer` protocol, a bundled bitmap font (Spleen) first, a pure Python TrueType rasterizer later, and `Surface` implementations may supply native text.
- **Text shaping and bidi.** Complex scripts need shaping (what HarfBuzz does) and the Unicode bidi algorithm. Start with simple left-to-right text and per-character advance widths. Since css step 11b the `dir` attribute sets `direction`, so block, flex, grid, float and list-marker positions follow it, but there is no bidirectional reordering: inline content, form controls included, is placed left to right. A `direction: rtl` table also keeps its columns left to right (Chrome puts the first column on the right). The static position of an absolutely positioned grid child ignores the grid's alignment properties and, in a right-to-left grid, can be on the wrong side.
- **Rasterizer performance.** Pure Python per-pixel loops are slow. Mitigations: work on spans instead of pixels, use `bytearray` slice assignment for fills, cache rendered glyphs, and accept that `ui` backends will usually draw with toolkit primitives instead. On the 800-section benchmark (`tools/bench_render.py`, 7,204 elements, 46,400 display list commands), `RasterBackend` takes ~66 ms for a 1024×768 viewport and ~258 ms for a 1024×16,384 full page, and `encode_png` takes ~309 ms for 1024×768.
- ~~**How the text backend represents overlapping boxes and positioned elements.**~~ Decided in step 2c: paint in the shared Appendix E stacking order so later boxes overwrite earlier cells; a box with an opaque background replaces cells under its padding box with spaces in its background colour (clearing split wide-character halves), a transparent box only writes its own text and images, and a translucent background tints existing cells without erasing text; cell-art image placements follow paint order, while pixel-mode placements (kitty, iTerm2, sixel) covered by a later box remain a listed gap.
- **Raster speed for the terminal's pixel mode** ([ADR 0012](../adr/0012-terminal-color-images-and-pixel-mode.md)). Pixel mode rasterizes the whole viewport on every change, so it is the most demanding user of `RasterBackend`. Rasterizing a strip taller than the viewport, painting only damaged regions and caching glyphs all help; whether pure Python is fast enough for comfortable scrolling is not known yet.
- **Step 6c-2 and 6c-3 form control gaps.** Controls are still: no editing, focus, caret, open lists or pickers, validation or clicking. A range input draws no tick marks from a `<datalist>` and is never vertical; an author border or background on a `<progress>` or `<meter>` does not switch off the drawn bar, as it does in Chrome; a progress bar or meter with `appearance: none` is a flat bar (Chrome shades a meter); A `<fieldset>`'s `align-content` has no effect (no block container supports it), and `overflow` on a positioned fieldset does not clip its absolutely positioned descendants. There are no scrollbars, so a text area or list box reserves no scrollbar width (Chrome adds 15px where scrollbars take room); the date and time types show their value as text in a box `size` 20 wide instead of a picker; a `multiple` select with `size=1` is a one-row list box; every radio button with `checked` shows as checked, also several of one group (browsers keep the last); an author border or background on a check box or radio button is painted around our image (Chrome ignores it unless `appearance` is `none`); a list box creates at most 1,000 rows past the first one in view; a `<button>` holding floats does not centre its content; `size`, `cols` and `rows` are capped at 1,000.
- **Step 6c-3c image gaps.** `width` and `height` on a `<source>`, which browsers use in place of those on the `<img>`, are ignored: they belong to the presentational hints of `css`, which does not know which source was chosen. Chrome takes a candidate of higher density when its URL is already loaded; we do not. `sizes=auto` is not supported, and `ex` and `ch` in `sizes` are 8px. The `alt` text in an SVG's box does not wrap. SVG images are not drawn (6e, 6f), and have no size in `background-image`. Older gaps that show with images: the columns of a grid are not sized again after `align-self: stretch` made an image wider; percentage widths of an image in a shrink-to-fit box, grid track or table cell are not resolved as in Chrome; an `<img>` without any source has no box.
- **Step 1a–5 layout and rendering gaps.** Presentational HTML hints reach CSS through the cascade ([ADR 0018](../adr/0018-presentational-hints-in-the-cascade.md)), list numbering follows the `list-item` counter's `counter-reset`/`counter-set` (so `<ol start>`, `reversed` and `<li value>` work), floats, `clear`, `<br clear>`, `<img align=left|right>`, `<table align=left|right>`, and HTML "align descendants" (`<center>`, `<div align>`, table section/row/cell `align`) are implemented, positioning (`relative`, `absolute`, `fixed`, `sticky` at scroll position 0) and CSS 2.2 Appendix E stacking contexts (`z-index`, `opacity < 1`, `transform`, `isolation`, `mix-blend-mode`, `filter` creating stacking contexts) are implemented, CSS Flexbox 1 (`flex`, `inline-flex`, single/multi-line, `flex-basis`/`grow`/`shrink`, `order`, Box Alignment 3, `gap`, automatic minimum size, baselines, intrinsic sizes, abs-pos static positions, and `z-index` on flex items) is implemented, CSS 2.2 §17 / CSS Tables 3 tables (`table`, `inline-table`, anonymous table fixup, sparse `colspan`/`rowspan` grid, auto/fixed layout, `border-collapse`/`border-spacing`, `empty-cells`, `visibility: collapse`, 6-layer backgrounds, captions, cell `vertical-align`, intrinsic sizes, baselines, and text-mode box-drawing borders) are implemented, and CSS Grid 2 (`grid`, `inline-grid`, explicit/implicit tracks, `repeat()`/`auto-fill`/`auto-fit`, `grid-template-areas`, line resolution and sparse/dense auto-placement, `fr`/intrinsic/`minmax()`/`fit-content()` track sizing, Box Alignment 3, `gap`, baselines, intrinsic sizes, abs-pos grid areas, and `z-index` on grid items) is implemented; unsupported block display types (`ruby*`) lay out as block; `subgrid` is treated as `none`, the §12 column re-resolution step for height-dependent widths is skipped, `justify-*: baseline` acts as `start`, `visibility: collapse` on flex and grid items treats as `visible`, and `-webkit-box` legacy display is out of scope; `opacity`, `transform`, `mix-blend-mode`, `filter`, and `clip-path` visual effects are not painted yet (only stacking-context / containing-block effects apply); sticky at scroll positions other than 0, anchor positioning, `contain`, `will-change`, and top-layer (`dialog`/popover) rendering are out of scope; `shape-outside`, `shape-margin`, floats in vertical writing modes, fragmentation (including repeating table headers across pages), `<td nowrap width>` quirks-mode hints, and `clear` on inline elements other than `<br>` are out of scope, and a negative margin that moves content above an already-expired float can miss it; the predefined counter styles of CSS Counter Styles 3 §6 are implemented (step 6c-4b), but `@counter-style` and `symbols()` are not; `quotes: auto` uses English typographic quotes (`“ ” ‘ ’`, or `" " ' '` when `ascii=True`) for all languages (per-language quotes are not implemented); `hyphens: auto` hyphenation dictionaries and full UAX 14 / Unicode bidi are out of scope (only spaces, hyphens, soft hyphens, zero-width spaces, and UAX 14 CJK ID/OP/CL/NS rules are implemented); box-drawing borders for non-table boxes in text mode are not implemented; `<hr>` uses a text-backend special case (1 row of `─`/`-` across its content box) because 1px borders snap to 0 cells; pixel-mode terminal image placements (kitty, iTerm2, sixel) covered by a later overlapping box are not clipped/occluded; non-solid border styles (`double`, `dashed`, `dotted`, `groove`, `ridge`, `inset`, `outset`) in the raster backend and non-solid `text-decoration-style` values are drawn solid; `BitmapFontMeasurer` ignores `font-family` (single bundled Spleen bitmap family); PNG gamma/ICC color management (`gAMA`, `iCCP`, `sRGB`) is ignored; only PNG, GIF, WebP and Huffman JPEG (sequential and progressive) are decoded without a user decoder (SVG is out of scope; arithmetic-coded, lossless, hierarchical and 12-bit JPEG are not planned), and only the first frame of an animation is drawn; GIF follows browsers rather than GIF89a (the background colour is ignored, disposal 2 clears to transparent), but a truncated or corrupt file is a broken image instead of a partly drawn one, the plain text extension is not rendered and no frame is decoded at a reduced size; JPEG differs from browsers in that chroma is upsampled by replication, not smoothed (the pixels are those of `djpeg -dct int -nosmooth`; a choice for speed), a truncated or corrupt file is a broken image instead of a partly drawn one (extra bytes after a complete scan are ignored, as in libjpeg, but extra bytes before a restart marker are an error), ICC profiles are skipped and samples treated as sRGB, a file without Huffman tables (a Motion-JPEG frame) is rejected, no file is decoded at a reduced size, a progressive file is shown only once all its data is there (never scan by scan), one of more than 100 scans is rejected, and when its scans do not deliver the low AC coefficients at full precision, libjpeg's smoothing between the blocks is not applied (such a file looks blockier than in a browser); exact `background-attachment: fixed` and `background-image` in text mode are not implemented; headless `overflow` output shows the initial scroll position (overflow propagation from root/`<body>` to the viewport is implemented; scrollbars, viewport scrolling, and `overflow-clip-margin` are gaps); terminal capability and cell-size detection as well as tmux/screen passthrough wrapping belong in `ui` (out of scope for `renderer`), and kitty Unicode placeholders, animation frames, and image deletion/full-screen redraws are not implemented.
- **Step 6c-4 gaps.** Found by comparing random pages with Chrome 158:
  - Chrome sizes a `middle`, `text-top` or `text-bottom` inline box together with what is shifted or taller inside it; we use the box's own line height, as CSS 2.2 words it.
  - A `top` or `bottom` box inside a shifted inline box takes that shift after the line is sized, as in Chrome, so it can stick out of the line. When a `top` or `bottom` inline box holds shifted or taller content, its group can still be sized differently from Chrome's (about 1 random line in 10 that has such a span; without them 4 lines in 300 differ, by a pixel at most).
  - `letter-spacing`, `word-spacing` and length or percentage `vertical-align` are limited to ±2^25 px, the end of Chrome's layout units, so that a line's sums stay finite.
  - In quirks mode Chrome leaves the strut and empty inline boxes out of some line heights; that quirk is not implemented.
  - The blocks inside a clamped box keep their full height; Chrome ends them at the last line. The box itself and what follows agree.
  - Older differences that remain: justification around inline-blocks, where `break-spaces` wraps, a trailing space of `nowrap` text is kept, and a `width: max-content` box can wrap text that ends in a soft hyphen.
  - `sub` and `sup` follow the HTML Standard's `line-height: normal`, which Chrome's sheet leaves out. Check boxes, radio buttons, range and color inputs keep the page's font size, so a percentage `vertical-align` on them differs, and a list box has another height and baseline than Chrome's.
  - `text-overflow` accepts two values and a string, which Chrome rejects. `text-wrap: pretty` and `stable` break as `auto`. Balancing works with `<br>` and inline-blocks, where Chrome balances only up to the first `<br>` or not at all.
- **Step 6d-2c gaps.** A group's bounds are generous (text by its widest possible line), so a layer can be larger than its content. Past `LAYER_BUDGET` pixels of open layers, nested groups with overlapping content are only approximately right and images and gradients in them are not faded. A positioned descendant is clipped by the rounded corners of at most 64 owners around it, the rest square. Group opacity is not applied to the canvas background of a root with `opacity`. The 1,000-card opacity benchmark is slow compared with a plain page (a layer per card), and hint stops are mixed in sRGB as measured for modern colours only against `lab()` and `oklch()` stops and a `color(display-p3)` one.
- **Step 6d-2b gaps.** Gradients are not dithered. Background tiles are snapped to whole pixels, so a fractional `background-size` drifts from Chrome's. A shadow of an inline element is drawn around each fragment, not sliced as one box. `text-decoration-color` written as the same colour as `color` also follows `-webkit-text-fill-color`. `background-clip: text` is not applied to the canvas background (a `body` or `html` background) or to table row and column backgrounds. Anti-aliased edges of rounded boxes with shadows differ by a few levels. A tile of a gradient cut by `background-repeat: round` is computed at the rounded size.
- **Step 6d-2a gaps.** Outlines of an inline element are drawn around each fragment, where Chrome joins them. Junctions of collapsed table borders differ, as they did before with solid borders. A 1px rounded border still lets a little more of the background through its edge than Chrome's. Thin (1 to 3px) dotted rounded borders whose inner edge curves come out greyer than Chrome's crisper dots. Anti-aliasing differs on curves and round dots, and Chrome's small round dots are slightly heavier. `TextBackend` draws no radii and no outlines.
- **Step 6d gaps.** A clip by path (a `Mask` can become one), gradient and pattern paints (`DrawPath.color` is a solid colour), hairline strokes, `miter-clip` and `arcs` joins and rendering of `DrawPath` by `TextBackend` (it ignores the command) are not done. A dash that ends within rounding of a vertex may or may not get a join, only one of the first and last dash of a closed path being on leaves them unjoined, and curves are stroked from their flattened form, exact to the tolerance. The mask is blended after it is complete, so a cancel can only come during rasterization. Compared with `rsvg-convert` (cairo), fills differ by less than about 30/255 on edge pixels (different anti-aliasing); strokes also differ where cairo offsets curves as polygons (tight curves and cusps, where our result matches a dense distance sampling) and at dashes on curves, whose length cairo measures coarsely.
- **Step 6c-4b gaps.** Found by comparing random pages with Chrome 158:
  - *Counters.* Chrome 158 does not follow Lists 3 literally and neither do we: a reset that finds a counter of the same name in scope makes a nested one that later siblings do not see; a counter made only by a `counter()` lookup is replaced, not nested, by a later reset; `ol`, `ul` and `menu` always reset `list-item` even when an author `counter-reset` names other counters (an explicit `list-item N` still wins, which Chrome ignores). Random pages with realistic counter use agree with Chrome (0 of 300 differ); pages built to provoke lookups of counters nobody made still differ (43 of 300). `display: contents` elements are given a frame of their own, as the spec's element tree has it; Chrome's layout tree gives their children the parent's. A `reversed()` counter other than `list-item` without a value starts at 0, where Lists 3 sums the increments in scope. `::marker`'s own `counter-*` properties and a counter made inside a replaced element's fallback content are not run. `content: none` on `::marker` still shows the generated marker. The right-to-left form of `disclosure-closed` is missing. Chrome prints `0)`, `-1)` for a reversed list's `counter(list-item)` in `::marker`; we print the numbers of the markers, as the spec has them.
  - *`aspect-ratio`.* Flex automatic minimum sizes (Flexbox §4.5) do not use the ratio, and a grid item with a ratio in an `auto` track does not contribute its ratio-derived size the way Chrome does. A shrink-to-fit box (float, inline-block, absolutely positioned) with an `auto` width does not take a width from `min-height` or `max-height` through the ratio, nor from its padding alone when it is empty, and an absolutely positioned box with a keyword width ignores a definite height. Chrome also transfers a definite height before clamping it by `max-height`, and treats a percentage height that behaves as `auto` as a height when it decides whether content sets a minimum; we do neither. Of 600 random flex, grid, block, float, inline-block and positioned pages (the review's generator, which mixes in more keywords and limits than the step's own), 133 differ from Chrome; at the step's own commit 101 of 200 did, and before the step 176 of 200.
  - *`stretch`.* In flex items the cross-axis `min-height`/`max-height` resolve against the container, not the line, and in grid items against the container, not the grid area. A block-axis `stretch` subtracts a percentage margin or padding as a percentage of the height, where CSS resolves it against the width. A margin that collapses with the parent's takes no room from a stretched block but stays on the box; floats, inline-blocks and absolutely positioned boxes always lose their margins from the size. 35 of 600 random pages differ from Chrome, all flex or grid.
  - *Sizing keywords.* 198 of 200 random flex and grid cases agree (a `fit-content` sized `max-width` in an auto track can differ by a fraction of a pixel). `flex-basis` keeps ignoring `min-content`, `max-content` and `fit-content` beyond what it did. Chrome also applies `justify-self` to block children, which we do not.
  - The other `-webkit-box-*` properties (`-webkit-box-flex`, `-webkit-box-align`, `-webkit-box-pack`, ...) are rejected, so a `-webkit-box` without clamping is a plain single-line row or column.
  - An inline-block that the ellipsis hides can still paint if it makes a stacking context. In text mode a negative spacing smaller than half a cell does nothing.
