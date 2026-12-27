# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.10.1] - 2026-12-27

### Added

- **CSS masks** (`mask-image` and the other `mask-*` properties, ADR 0052), so icons drawn with them show as shapes instead of solid squares: images, SVG and gradients as mask layers, `alpha` and `luminance`, the four `mask-composite` operators, placed and tiled as backgrounds are. New display commands `PushMask` / `PopMask` with `MaskLayer`. Text mode draws no mask, and leaves out the background of a masked box with nothing in it.

### Changed

- **`c` in the terminal browser opens the context menu under the mouse** when the mouse has moved over the page since Tab last moved the focus, so terminals that keep the right button for their own menu can still reach it; Shift+F10 stays with the focused element.

## [0.10.0] - 2026-12-27

### Added

- **Saving a page** (ADR 0049): "HTML only", the document as it came, without asking for it again, or "complete", `NAME.html` with a `NAME_files` folder of its style sheets, images and scripts. `Navigator.page_source()`, `PageSession.describe_for_saving()`, `driver.save` and `Downloads.save()`.
- **Ctrl+S in the Wayland window and `s` or Ctrl+S in the terminal browser** save the page to the downloads folder, as does "Save page as" in either menu and in the context menu of the page.
- **The terminal browser and the Wayland window show a page before its images have arrived** (ADR 0046). The first paint waits for the document and its blocking style sheets; images, background images and web fonts fill in as they come, keeping scroll position, focus, typed text and find. `Navigator(progressive=True)` with `changed` and `loaded` events and `navigating`; `Page.resources_arrived`, `Page.pending_sheets`, `Page.set_viewport`; a loader may raise `ResourcePending`. `--dump` and `--screenshot` still wait for everything.
- **The page driver selects text** (ADR 0047): press and drag, double and triple click, Shift+click, `select_all`, `selected_text`; the selection is drawn in pixel and cell frames.
- **Select and copy in both browsers:** drag, double and triple click and Ctrl+A in the terminal browser and the Wayland window; Shift+click in the window. Ctrl+C and Ctrl+Shift+C (window) and `y` and Ctrl+Y (terminal) copy the selection when there is one. **Changed:** with a selection, `y` and Ctrl+Shift+C copy it instead of an address.
- **Text fields have a selection:** Shift and Ctrl with the arrows, Home and End, drag, double and triple click; typing replaces it and `delete_selection` cuts it.
- **A scroll bar in the Wayland window,** which can be dragged.
- **A right-click menu in the Wayland window** (also the Menu key and Shift+F10): open a link or image in a new tab, save it, copy its address or a link's text; cut, copy, paste and select all; back, forward, reload (ADR 0048). `PageSession.context_at` and `context_url`, `Navigator.refusal`, `Page.image_source`.
- **The same menu in the terminal browser,** on a right click, `c` or Shift+F10.
- **`position: fixed` and `sticky` boxes and `background-attachment: fixed` stay in the view while scrolling** (ADR 0050), in the window, the terminal and `Page.paint`, without a new layout. Links, find, the caret and the selection follow them.

### Changed

- **The Wayland window scrolls at once** (ADR 0051): it moves the page it has, shows the parts not drawn yet in the background colour, and the engine's frames follow. A slow page no longer holds back the wheel, touchpad, keys or scroll bar. When idle the engine draws the page around the view too, so a scroll usually shows real pixels.
- **The terminal scrolls at once** too (ADR 0051): the rows move as the key or wheel arrives, the frame follows, and the terminal is read meanwhile, so Stop and quit work during it.
- What a style sheet names (backgrounds, fonts, `@import`) is fetched by the fetch threads, so a tab no longer waits for the network while it draws.
- **The Wayland window's scroll bar no longer covers the page:** the page is laid out beside it, as in Chrome, so what is at the right edge can be read and clicked, and the window can be resized there. `frame_pixels(scrollbar=)`; `Page.set_viewport(scrollbars=)`, `Page.viewport_overflow`.
- **A HiDPI or fractionally scaled window draws about as fast as an unscaled one** (times its pixels): text is rasterized at the device size instead of drawn small and resampled. A scrolled frame at scale 2 of a long page took 2 to 3 seconds and takes under 0.1.
- **Scrolling moves the last frame** and paints only the strip that came into view, and the engine process sends only that: a step on a long page takes about 3 to 10 ms of engine time.
- **Scrolling in the terminal's pixel mode sends only what is new:** the shell takes moved frames from the engine and keeps one image per row of cells, so a one-line step writes about 4 KiB with kitty (was 105) and takes under 0.1 s with sixel (was 0.5). A menu or list no longer hides the whole page, only the rows it covers. The sixel encoder is faster for pictures of many colours.
- **Pixel mode and sixel in the terminal are faster:** a scrolled step with kitty on a long page took 0.8 s and takes about 0.03, and sixel encoding of a full screen went from 1.2 s to 0.5.

## [0.9.0] - 2026-12-26

### Added

- **Pause and resume downloads,** in the terminal browser (`p` in the list) and the Wayland window (Pause or Resume, and Downloads in the `⋮` menu). `Downloads.pause` and `resume`.
- **The list of downloads survives a restart,** in `$XDG_STATE_HOME/fastenough/downloads.json`; quitting keeps the partial files of downloads that can be resumed, as paused.

### Changed

- **Quitting does not wait for a connection** that is still being made: `net` connects without blocking, so a fetch can be stopped in every state.

### Fixed

- **Downloading a local file over 64 MiB** works: `file:` bodies stream from the file through `Session.open`, and a retried copy resumes.
- A navigator without a download manager no longer saves the body of an error status (400 and up) as a file, and `fastenough --dump` names the status.
- Opening a download link in a new tab (middle click, Ctrl+Enter in the terminal, Ctrl+click in the window) downloads the file, as in Chrome, instead of showing it.

## [0.8.0] - 2026-12-26

### Added

- **Downloads in the terminal browser and the Wayland window:** files stream to disk while you keep browsing, with progress in the terminal's status line or a button in the window's bar, a list (`D`; Ctrl+J or Ctrl+Shift+Y in the window) to cancel, retry (resuming where the server allows), remove and copy the path, and `<a download>` links. No size limit, nothing overwritten, made executable or opened. `driver.Downloads` and `net.Session.open` (a response's head first, then its body in memory or to a file) came with it (ADR 0044).
- **A browser window on Wayland:** `fastenough --shell wayland [URL]` opens a window on GNOME and other Wayland desktops, written in pure Python: back, forward, reload, the address bar, links, forms, find, scrolling, resizing and fractional scaling, light and dark. No input methods yet. `PageSession.update_elements` and `SandboxPages.prepare` came with it.
- **Tabs and a menu in the Wayland window:** a tab strip with two or more tabs, Ctrl+T, Ctrl+W, Ctrl+Tab and Alt+1 to 9, background tabs with a middle click or Ctrl+click, links with a `target` in a new tab; a `⋮` menu (F10) with the actions, zoom, color scheme, fonts and help. Minimize, maximize and close stay in the top right corner, in the strip when there is one.
- **Animated images play in the Wayland window:** GIF, WebP and APNG, stopped for hidden tabs and minimized windows, with Animations (Play or Pause) in the menu. The window buttons now keep one place with one tab or many; the tab strip is 38 px high for that.
- **Copy and paste in the Wayland window:** Ctrl+C, Ctrl+X, Ctrl+V and Shift+Insert in the address bar, the find bar and page fields, Ctrl+C on a focused link, and Ctrl+Shift+C for the page's address. `PageSession.clear_field` came with it.

### Changed

- **Short addresses:** `example.com` now means `https://example.com` and `localhost:8000` means `http://localhost:8000`, on the command line and in both address bars. An existing file still wins, and a missing name with a file ending, such as `page.htm`, is reported as a missing file rather than tried as a host.
- **Every display setting is in the terminal browser's menu** (`m`): how images are drawn, text or pixels, fonts, color scheme, the page's or the terminal's colors, color depth and animations, each with its current value, without restarting. `--images` with a character method no longer turns the terminal's image protocol off: real images and pixel mode can still be chosen, and `--pixels` works with it.

## [0.7.0] - 2026-12-25

### Added

- **Tabs, a navigation bar and a menu in the terminal shell:** back, forward, reload or stop, the address and a menu at the top, usable with keys and the mouse; up to 32 tabs (Ctrl+T, Ctrl+W, Alt+1 to Alt+9, middle click or Ctrl+Enter for a background tab), and links with a `target` open in a new tab. `driver`'s navigation requests gained `target`, and `Navigator.load` an `opener`.
- **Animated WebP and APNG** play in the terminal shell, as animated GIFs do.
- The terminal browser takes `--images` (how text mode draws images, as `--dump` does; for example `--images braille`) and `--pixels` (start in pixel mode).

### Changed

- `fastenough --screenshot` and the terminal browser's pixel mode (`p`) draw text with the installed TrueType and OpenType fonts by default; `--fonts bitmap` gives the built-in bitmap font as before.

### Fixed

- A background image, box shadow, outline, clip path or aspect ratio of an element with mixed inline and block content was applied a second time to the part the engine wraps in a box of its own.

## [0.6.0] - 2026-12-25

### Added

- **A browser in the terminal:** `fastenough [URL]` (or `fbrowse`) browses the web without JavaScript in any terminal: links, forms (text fields, check boxes, radio buttons, lists, submit), find in page, history, reload and stop, downloads, the mouse, and a progress bar that names what is loading. Images are drawn as character art, or as real pixels in terminals with the kitty, iTerm2 or sixel protocols, and `p` shows the whole page as pixels. `y`, `Y` and Ctrl+Y copy a link, the page's address or a field's text through `OSC 52`, and pasting works in the address bar, the find bar and text fields. The cursor takes a colour that shows on the cell under it. `?` lists the keys.
- **Headless front end:** `fastenough --dump URL` prints a page as text (with colours on a terminal) and `fastenough --screenshot FILE URL` saves it as a PNG.
- **A sandbox on Linux:** web pages are parsed, styled, laid out and painted in an engine process locked with seccomp, Landlock, `no_new_privs` and resource limits (`fastenough.sandbox`: `lock`, `SandboxPages`, `EngineProcess`). Without a sufficient lock, only `about:` pages open unless `--no-sandbox` is given. Messages from the engine are checked and bounded, so a taken-over engine cannot make the browser process use much memory.
- **Light and dark color schemes:** `--color-scheme {light,dark,terminal}` (or `FASTENOUGH_COLOR_SCHEME`, default `light`) is the preference pages see through `prefers-color-scheme`, `color-scheme` and `light-dark()`; `terminal` follows the terminal's background, read with `OSC 11`. The system colours have Chrome's dark values. `d` switches the scheme in the terminal shell. `--colors terminal` keeps the terminal's own background and text colour in text mode and fixes text whose contrast is too low.
- **The page driver** (`fastenough.driver`): `PageSession` holds one page and gives frames as pixels or cells, pointer and key input, forms, find and scrolling; `Navigator` holds history, fetches, downloads and error pages. Front ends are built on these.
- **`fastenough.net`:** fetches `http:`, `https:`, `file:`, `data:` and `about:blank`, with redirects, `gzip` and `deflate`, size and time limits, progress and cancellation, and a loader for `renderer.Page` that keeps web pages away from local files.
- **Cookies and an HTTP cache** in `net`: `CookieJar` (RFC 6265bis as Chrome does it, third-party cookies blocked, `Partitioned` cookies) and `MemoryCache` (RFC 9111, private, partitioned by top-level site), both replaceable and both in memory only.
- **Web fonts:** `@font-face` with `url()`, `data:` and `local()` sources, `unicode-range`, descriptor ranges and the metric overrides, loaded only when a character needs them, when `Page(fonts=...)` opts in.
- **CFF fonts:** OpenType fonts with CFF outlines (`.otf`, CFF-flavoured WOFF), name-keyed and CID-keyed, in system fonts and in `@font-face`.
- **SVG:** linear and radial gradients, `<clipPath>` and CSS `clip-path` shapes (on HTML too), group opacity, and `<text>`/`<tspan>`.
- **Forms in the DOM:** live control state (value, checkedness, selectedness), form submission with every encoding, constraint validation and radio groups (`dom/forms.py`).
- **BMP images:** a pure Python decoder for every bit depth, bit fields and RLE (`decode_bmp`, `BmpDecoder`).
- **A pure Python Wayland client layer** (`fastenough.ui.wayland`): the protocol, shared-memory buffers, windows, fractional scaling, the pointer and cursors, and the keyboard with an XKB keymap parser. No shell uses it yet; `python -m fastenough.ui.wayland.demo` shows a window.
- `renderer`: `Page.hit_test`, focus rings and find highlights, `TextGrid.to_data`/`from_data`, and terminal output helpers that import no engine.
- `tools/render.py` renders web URLs.
- Text mode (the terminal shell, `--dump`) draws SVG images and CSS background images, which used to show as `[alt]` or nothing.
- `utils.data_url`, the Fetch Standard's `data:` URL processor.
- **Animated GIFs** play in the terminal shell, in text and pixel mode, with Chrome's timing; `a` pauses them. `renderer.Animations`, `PageSession.advance_animations`.

### Changed

- The command is now `fastenough`, with `fbrowse` as a short alias; `feb` is gone.
- Text mode draws pages on white with black text, as a browser does, whatever the terminal's own colours (see `--colors terminal` above).
- `data:` URLs follow the Fetch Standard: `data:base64,...` is no longer read as base64.

### Removed

- The `gnome` shell placeholder and the `fastenough[gnome]` extra (PyGObject). A pure Python Wayland shell replaces them (ADR 0043); on Linux `fastenough` runs the terminal shell until then.

### Known limits

- No JavaScript yet. The sandbox exists only on Linux: on macOS and Windows web pages open with `--no-sandbox` only, unprotected. Large pages are slow, and the terminal shell has no tabs or bookmarks yet.

## [0.5.0] - 2026-12-24

### Added

- **Counters:** `counter()`, `counters()`, `counter-reset`, `counter-increment` and `counter-set` work in `content` and `::marker`, with the predefined counter styles of CSS Counter Styles 3 (roman, alphabetic, Greek, Armenian, Georgian, Hebrew, the Indic and other digit sets, the Japanese kana, the CJK ones and the bullets). List markers use the same formatter, so `list-style-type` now covers all of them, and `list-style-type: "<string>"` shows its string.
- **`aspect-ratio`** in layout: blocks, floats, inline-blocks, absolutely positioned boxes, flex and grid items, replaced elements (`<img width height>` included) and intrinsic sizes.
- **`stretch` and `-webkit-fill-available`** in `width`, `height`, `min-*`, `max-*` and `flex-basis` (and their logical twins), in `css` and in layout.
- **Sizing keywords on flex and grid items:** `min-content`, `max-content` and `fit-content` in `width`, `min-width` and `max-width` now take effect.
- **Inline text CSS:** `vertical-align` on inline content, `letter-spacing` and `word-spacing`, `white-space-collapse`, `text-wrap` (with `balance`), `text-overflow: ellipsis` and `-webkit-line-clamp`. `DrawText.letter_spacing`.
- **WebP images:** a pure Python decoder for lossy, lossless and transparent WebP, and the first frame of an animated one. `decode_webp`, `WebpDecoder`. Pages show WebP images and choose `<source type="image/webp">`.
- **Painting:** all border styles, `border-radius` and outlines; linear, radial and conic gradients; `box-shadow`, `text-shadow` and `background-clip: text`; rounded `overflow` clips; `opacity` on whole stacking contexts; 2D transforms. Images and gradients in `content` and `list-style-image`. They are drawn by an anti-aliased path filler (`renderer.vector`, replaceable through `RasterBackend(path_rasterizer=...)`).
- **SVG:** inline `<svg>` is drawn (shapes, paths, `viewBox`, `preserveAspectRatio`, `<g>`, `<use>`, `<symbol>`, fill, stroke and dashes), and SVG files are images everywhere other images are (`<img>`, backgrounds, `content`, `list-style-image`, `srcset`), isolated as in browsers: no scripts and no external loads. The SVG presentation attributes and properties (`fill`, `stroke`, `cx`, `d: path()` and the others) are in the cascade, with unitless lengths where Chrome accepts them.
- **Fonts:** TrueType and WOFF 1.0 parsing (`VectorFont`), a measurer for one font (`TrueTypeMeasurer`), an index of the installed fonts (`SystemFontSource`, behind the replaceable `FontSource` protocol), CSS Fonts 4 matching with per-character fallback (`FontMatcher`), and `MatchingMeasurer`, which lays text out and draws it anti-aliased with the matched faces, synthetic bold and oblique included. Opt in with `Page(fonts=...)` or `tools/render.py --fonts system`.
- **Container queries** (`@container`, size and style queries, container units) and size containment, in the cascade and in layout.
- **`@scope`**, with scope proximity in the cascade.
- **Quirks mode** in values (hashless colours, unitless lengths) and selectors, and the form validity pseudo-classes (`:valid`, `:invalid`, `:in-range` and the others) as Chrome computes them.
- **DOM events:** `add_event_listener`, `dispatch_event`, `Event`, `CustomEvent`, `MouseEvent`, `AbortController` and `AbortSignal`, following the DOM Standard's dispatch, and `MutationObserver`.
- **Incremental parsing and script hooks:** `dom.Parser` takes HTML in chunks, as text or bytes, with the same result as `dom.parse`. With a `ScriptHost` it prepares scripts, stops at blocking ones, runs deferred ones before `DOMContentLoaded`, and supports `Document.write`, `Document.ready_state` and `readystatechange`, so a JavaScript engine can be plugged in.

### Changed

- `list-item` is an ordinary counter: it starts in the element that resets it and ends where its scope does, so a `<li>` outside a list restarts at 1 instead of continuing a document-wide count, and `counter-reset` on any element (not only `ul`, `ol` and `menu`) and `counter-increment` on a list item are honoured.
- `CellMeasurer` has an `ascii` field, set by `TextBackend(ascii=True)`.
- `ComputedStyle` has no `white-space` key any more: read `white-space-collapse` and `text-wrap-mode`. `white-space` still parses, as their shorthand.
- `text-overflow: fade` and `fade()` are rejected, since nothing draws them.
- A `Surface` that draws its own text should honour `DrawText.letter_spacing`.
- Pages look different than in 0.4.0: borders, gradients, shadows, rounded corners, transforms, inline SVG and SVG images are now drawn.
- `StyleResolver` computes `font-size: medium` to 13px for a lone `monospace` family, as browsers do. `Page` keeps 16px while it uses the bitmap font.
- `dom.parse` and `dom.parse_bytes` are built on `dom.Parser`; their results are unchanged.

### Fixed

- Removing many children from the end of an element was quadratic; it is linear now.
- Matching cost in no-quirks documents went back to what it was before quirks mode, and `:has(:scope ...)` inside `@scope` is linear.

## [0.4.0] - 2026-12-14

### Security

- **Versions 0.2.0 and 0.3.0 are affected; upgrade if you print pages you do not trust to a terminal.** A page could send control sequences to the terminal it was printed on, from its text, its attributes and its link URLs, for example to write the clipboard. `TextGrid.to_string`, `TextGrid.to_ansi` and `terminal.grid_to_terminal` now write U+FFFD for control characters, drop the characters that reorder text, and percent-encode both in link URLs. The log warning about a failed image is cleaned too.

### Added

- **Image formats:** a JPEG decoder (sequential and progressive, with EXIF orientation) and a GIF decoder that returns every frame, both pure Python. Pages show the first frame of an animation. `decode_jpeg`, `decode_gif`.
- **Replaceable image decoders** (ADR 0019): `Page(image_decoders=...)` adds or replaces decoders through the `ImageDecoder` protocol, and `Page.image_errors` lists the images that failed. A loader can return a `Resource` to pass on the `Content-Type`.
- **Form controls:** text inputs, text areas, buttons, check boxes, radio buttons, selects, file, range and color inputs, `<progress>` and `<meter>` are drawn in the state their attributes describe, in pixels and in text. A `<legend>` sits on the border of its `<fieldset>`. Nothing is interactive yet.
- Responsive images: `<img srcset sizes>` and `<picture>` with `<source media type>` choose one image for the viewport and resolution, which has its density-corrected natural size.
- SVG images take their natural size from `width`, `height` and `viewBox`, with their `alt` text inside the box. They are not drawn yet.
- Progress reports and cancellation (ADR 0020): `dom.parse`, `dom.parse_bytes`, `css.document_stylesheets`, `css.parse_stylesheet` and `renderer.Page` take `progress=`, a callback that hears what the engine is doing and can stop it by raising `ProgressCancelled`. `ProgressLog` lists the slowest work, and `tools/render.py --progress` shows both. Image decoders may report through `DecodeRequest.progress`; `decode_image`, `decode_png`, `decode_jpeg` and `decode_gif` take `progress=`.
- `css.media.parse_media_condition` and `css.media.resolve_media_length`, `renderer.NaturalSize`, and `ReplacedBox.natural` (`ReplacedBox.image` is now `None` for an image that cannot be drawn).
- `@property`: registered custom properties, typed and computed, as Tailwind 4 needs for its borders and shadows (`css.PropertyRule`, `StyleResolver.registered_property`).
- **Quirks mode:** documents without a modern doctype get the quirks-mode style rules and layout (`StyleResolver(document_mode=...)`, which `Page` takes from the document).
- **CSS values:** the small, large and dynamic viewport units, `vi`, `vb`, `lh`, `rlh`, `cap`, `ic` and the root font units; `round()`, `mod()`, `rem()`, `abs()`, `sign()`, the trigonometric and exponential functions; `env()`; relative colors and `contrast-color()`; `image-set()`.
- **CSS properties:** `all`, `background-position-x`/`-y`, `text-decoration-thickness`, `text-underline-offset` and related ones, multi-keyword `display`, and the `-webkit-` names browsers still accept.
- **CSS selectors:** `:lang()`, `:dir()`, `:indeterminate`, the media state and `-webkit-any` pseudo-classes, `@namespace` with prefixes, the highlight pseudo-elements, and the shadow tree selectors (`:host`, `::part()`, `::slotted()`), which match nothing but no longer drop their whole rule. More media features.

### Changed

- Quirks mode applies the margin collapsing quirks in layout, so computed styles keep the default margins.
- `background-position` is now a shorthand: computed styles hold `background-position-x` and `background-position-y` instead.
- Form controls now take space in layout, so pages that have them lay out differently than in 0.3.0.

### Fixed

- An absolutely positioned box inside an empty block was placed below that block's bottom margin, or at the top of the page when the page had a float.
- Floats at the start of a page or after an empty block are placed as browsers do, also with `clear` after them.
- An empty `overflow: hidden` or `flow-root` block no longer lets its own margins collapse through it.
- An image with `width` or `height` set keeps that size when a `min-*` or `max-*` limits the other one, and a minimum above the maximum wins, as CSS 2.2 §10.4 says.
- An image that is a flex or grid item stretches as in browsers: by default in flex, and with `stretch` in grid, with its other size following its ratio. An enlarged image in a flex row can shrink to its own width.
- `image-set()` chooses for the resolution of the resolver's `MediaContext`, not always for 1.
- Layout time of a table with collapsed borders grows with its size, not with the square of its row count.
- `<th>` text is centred by default, and `text-align: match-parent` resolves to the parent's alignment.
- Percentage heights on the root element resolve against the viewport, and floats get their parent's definite height.
- `opacity: 0` is laid out but not painted, and the text backend no longer draws `visibility: hidden` text.
- Colors are rounded half up, as browsers do.

## [0.3.0] - 2026-12-11

### Added

- **Layout** in `fastenough.renderer`, in both the raster and the text backends:
  - Intrinsic sizes (`min-content`, `max-content`, `fit-content`), `inline-block`, block formatting contexts, `overflow` clipping, and `background-image` painting with tiling.
  - Floats and `clear` (CSS 2.2 §9.5), with lines flowing around floats, `<br clear>`, `<img align>`, `<table align>`, and HTML "align descendants" (`<center>`, `<div align>`).
  - Positioning: `relative`, `absolute`, `fixed` and `sticky` (at the initial scroll position), and CSS 2.2 Appendix E stacking contexts with `z-index` paint order.
  - Flexbox (CSS Flexbox 1): single and multi-line, `flex-basis`/`grow`/`shrink`, `order`, Box Alignment, `gap`, automatic minimum sizes, baselines and `inline-flex`.
  - Tables (CSS 2.2 §17 and CSS Tables 3): anonymous table objects, `colspan`/`rowspan`, automatic and fixed layout, `border-collapse` and `border-spacing`, captions, cell `vertical-align`, and box-drawing borders in text mode.
  - Grid (CSS Grid 2): explicit and implicit tracks, `repeat()` with `auto-fill`/`auto-fit`, `grid-template-areas`, line and sparse/dense auto-placement, `fr`/`minmax()`/`fit-content()` track sizing with `min-height`/`max-height`, alignment, `gap`, baselines and `inline-grid`. Hostile grids (10,000-track spans, thousands of locked items) stay fast and never fail to place.
- `Page(..., viewport_height=...)` for `vh` units and fixed positioning, and the `DrawTiledImage` display-list command.
- **Presentational hints** (ADR 0018): HTML attributes such as `bgcolor`, `text`, `width`, `height`, `cellpadding`, `cellspacing`, table `border`, `<font color face size>`, `<body marginwidth>`, `<hr size>`, `<img hspace vspace border>`, list `type`, `<ol start reversed>`, `<li value>` and `<br clear>` now reach the cascade, ranked between user and author styles as CSS Cascade 5 specifies, so any author rule overrides them.
- `fastenough.utils.microsyntax`: HTML's integer, dimension and legacy color parsers (`"chucknorris"` included).
- `light-dark()` colors and the `color-scheme` property, resolved against `MediaContext.prefers_color_scheme`.
- `values.URL.base`: a `url()` remembers the URL of the style sheet that declared it, so relative URLs in linked and imported sheets resolve against the sheet, not the document.
- List markers follow `counter-reset`/`counter-set` on `list-item`, so `<ol start=5>`, `<ol reversed>` and `<li value>` number correctly.

### Fixed

- `<table border=0>` no longer gives its cells an inset border.
- An author `width: auto` on an `<img>` now beats its `width` attribute (the renderer-side stand-in is gone).

## [0.2.0] - 2026-12-10

### Added

- **Page renderer (`fastenough.renderer`)**: renders a parsed document with its styles to pixels or to terminal text, standard library only.
  - `Page(document, viewport_width=..., url=..., loader=...)`: box tree generation (anonymous boxes, `display: none`/`contents`, `::before`/`::after` text, list markers), block layout with margin collapsing and min/max sizes, inline layout with line breaking at break opportunities (including CJK), the inline box model, `text-align`, `text-indent` and `white-space`. One `loader` callable fetches `<link rel="stylesheet">` sheets and images; `data:` URLs are decoded without it.
  - `<img>` as a replaced element: intrinsic and attribute sizes, CSS sizes with `max-width: 100%`, `object-fit`/`object-position`, baseline alignment, and `alt` text when an image fails.
  - `RasterBackend`: a deterministic RGBA rasterizer (backgrounds, borders, text decorations, clipping, scaled images) with the bundled Spleen bitmap font, `encode_png`/`write_png`, and `to_image()`.
  - A display list (`FillCanvas`, `FillRect`, `DrawBorder`, `DrawText`, `DrawLine`, `DrawImage`, `PushClip`, `PopClip`) between layout and the backends.
  - `TextBackend`: lynx-style text output on a character grid with styled cells, link references (`to_string(references=True)`), ANSI colors at four depths (`to_ansi()`), `overflow="grow"` or `"wrap"`, and limits against hostile pages (`max_rows`, `max_width`, `max_cells`, `max_image_cells`).
  - Images in text mode as half-block, quadrant, sextant, braille or ASCII art (`images=`), with `TextGrid.images` placements.
  - `decode_png` for every PNG color type, bit depth and interlacing, bounded against decompression bombs, and `scale_image`.
  - `fastenough.renderer.terminal`: kitty, iTerm2 and sixel image encoders, and `grid_to_terminal()` to print a page with real images in terminals that support a graphics protocol.
- **CSS**: filters, counters (`counter-reset`/`-increment`/`-set`, `counter()`/`counters()` in `content`), the remaining font longhands and `font-variant`/`font-synthesis`, `@font-face` (`StyleResolver.font_faces()`), overflow and scroll-snap properties, `clip-path` and basic shapes, `shape-outside`, and the `mask` properties.
- `tools/render.py` (render a local HTML file to PNG, text, ANSI or terminal images) and `tools/bench_render.py`.

### Changed

- The package now bundles the Spleen 2.3.0 bitmap font (BSD 2-Clause), and the license expression is `MPL-2.0 AND BSD-3-Clause AND BSD-2-Clause`.
- `overflow: visible` computes to `auto` when the other overflow axis is scrollable, as CSS Overflow 3 requires.

## [0.1.0] - 2026-12-09

### Added

- **HTML parser and DOM (`fastenough.dom`)**: WHATWG-compliant HTML tokenizer and tree builder (`parse`, `parse_bytes` with BOM/HTTP/`<meta>` encoding sniffing, `parse_fragment`), full node hierarchy (`Document`, `DocumentFragment`, `DocumentType`, `Element`, `TemplateElement`, `Text`, `Comment`), namespaces (HTML, SVG, MathML), `ClassList`, selector queries (`query_selector`, `query_selector_all`, `matches`), and HTML serialization (`inner_html`, `outer_html`).
- **Encoding utilities (`fastenough.utils.encoding`)**: WHATWG Encoding Standard label lookup, BOM sniffing, and replacement-mode byte decoding across 40 encodings.
- **CSS engine (`fastenough.css`)**: CSS Syntax Level 3 tokenizer and parser, Selectors Level 4 matching (including `:is()`, `:where()`, `:not()`, `:has()`, `:nth-child()`/`of`, and CSS nesting `&`), `@import`, `@media`, `@supports`, `@layer`, `@keyframes`, CSS custom properties and `var()`, `calc()`/math functions, modern color spaces and `color-mix()`, logical properties, `StyleResolver` cascade and computed values, `default_stylesheet()` (WHATWG user-agent sheet), `document_stylesheets()` (`<style>` and `<link rel="stylesheet">` collection), and CSSOM serialization (`fastenough.css.serialize`).
- **Typing support**: PEP 561 `py.typed` marker, `fastenough.css.protocols` (`SelectableElement`, `SelectableRoot`, `DocumentProtocol`, `StylesheetLoader`), and full type annotations on the public API.
- **Documentation & packaging**: Public API reference (`docs/api.md`), `CONTRIBUTING.md`, PEP 639 license metadata (`MPL-2.0 AND BSD-3-Clause`) with `THIRD_PARTY_NOTICES`.
- **Browser CLI (`feb`)**: Placeholder launcher and platform shells (`terminal`, `gnome`, `macos`, `windows`, `android`) that print `"not implemented yet"`.

### Changed

- Supports Python 3.11 and newer (0.0.1 required 3.15).

- Relicensed from `GPL-3.0-only` to `MPL-2.0` (with `BSD-3-Clause` for bundled WHATWG material).

## [0.0.1] - 2026-11-30

### Added

- Initial PyPI name reservation (`GPL-3.0-only`).
