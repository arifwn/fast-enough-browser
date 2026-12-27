# fastenough

A web browser written in pure Python, with **no dependencies outside the standard library**. It browses in your terminal today, with colours, images, forms, history and a sandbox, prints pages as text and takes screenshots. There is no JavaScript yet.

Its parts are a library too: an HTML parser and DOM, a CSS engine and a page renderer to PNG and to the terminal (`fastenough.dom`, `fastenough.css`, `fastenough.renderer`, `fastenough.net`, `fastenough.driver`), see [Use it from Python](#use-it-from-python).

![The Wikipedia main page rendered by fastenough 0.6.0 (left) and by Google Chrome (right)](https://raw.githubusercontent.com/arifwn/fast-enough-browser/master/docs/images/wikipedia-fastenough-vs-chrome.jpg)

*`https://en.wikipedia.com/` at 1280 by 900: left, fastenough with the installed fonts (`fastenough --screenshot URL`; in 0.6.0, `tools/render.py URL --fonts system`); right, Google Chrome. fastenough runs no JavaScript yet, and Wikipedia shows its "Appearance" sidebar only when JavaScript runs (Firefox with JavaScript off shows none either). The grey squares are icons drawn with CSS `mask-image`, which fastenough does not paint yet.*

![The Wikipedia main page in the fastenough terminal browser: text mode with images in block characters, text mode with real images in Ghostty, and pixel mode](https://raw.githubusercontent.com/arifwn/fast-enough-browser/master/docs/images/wikipedia-terminal-modes.jpg)

*The same page in the terminal browser (`fbrowse`, Ghostty at 140 by 42 cells): text mode with images drawn in block characters (`--images sextants`; any terminal with colour gets half blocks by default), text mode with real images (terminals with the kitty, iTerm2 or sixel protocols), and pixel mode (`--pixels`, or the `p` key).*

## Browse

```sh
pip install fastenough
fbrowse 'https://en.wikipedia.org/wiki/Python_(programming_language)'
```

It needs Python 3.11 or newer (every CPython version the Python Software Foundation still supports) and nothing else. `fbrowse` (or `fastenough`) opens the page in the terminal. The keys you need first:

| Key | Does |
|---|---|
| `g` | type an address or a file path |
| Tab, Shift+Tab | move between links and form fields |
| Enter | follow the link, press the button |
| Backspace, Alt+Left / Alt+Right | back / forward |
| Space, PageUp/PageDown, arrows, wheel | scroll |
| Ctrl+T, Ctrl+W, Alt+1 to Alt+9, `]` / `[` | new tab, close tab, pick a tab, next / previous tab |
| `m` | the menu (the `⋮` at the top right), with the display settings (images, text or pixels, fonts, colors); the bar's buttons and the tabs can be clicked too |
| `/`, `n` | find in the page |
| `p` | show the page as real pixels (kitty, iTerm2, WezTerm, foot, other sixel terminals) |
| `d` | light or dark |
| drag, double or triple click, Ctrl+A | select text (a word, a paragraph, everything) |
| `y` / `Y` | copy the selection, else the link's address, else the page's / the page's address |
| right click, `c` (under the mouse, or the focused link or field), Shift+F10 | a menu: open in a new tab, save a link or image, copy their addresses, edit a field |
| `s`, Ctrl+S | save the page: HTML only, or complete with its style sheets and images |
| `D` | downloads: progress, `p` pause or resume, cancel, retry, copy the path |
| `?` | every key |
| `q` | quit |

Without a terminal:

```sh
fbrowse --dump https://example.com/                     # the page as text, with numbered links
fbrowse --screenshot wiki.png --width 1280 https://en.wikipedia.org/
```

### Pixel mode

Press `p` in the browser to switch between text and pixels. In pixel mode the page is drawn as a picture, the way a desktop browser draws it, with the installed fonts, and sent to the terminal as an image; the address and status bars stay text. Press `p` again to go back to text. This and every other display setting is also in the `m` menu.

It needs a terminal that shows images: the kitty graphics protocol (kitty, Ghostty, WezTerm, Konsole), iTerm2's (iTerm2, WezTerm) or sixel (foot, Windows Terminal, mlterm, xterm started as `xterm -ti vt340`). `fbrowse` asks the terminal what it supports when it starts; where it finds none, or inside tmux and GNU screen, `p` says "this terminal shows no images", and images are drawn with coloured block characters instead.

```sh
fbrowse https://en.wikipedia.org/            # then press p
fbrowse --pixels https://en.wikipedia.org/   # start in pixel mode
fbrowse --fonts bitmap https://example.com/  # pixel mode with the built-in bitmap font
fbrowse --images sextants https://en.wikipedia.org/  # text mode, images in finer block characters
```

The picture is scaled so that 16 pixels of the page fill one row of text, so a terminal with a larger font shows a larger page. In text mode those terminals already show the page's images as real images, between the text.

### More on the terminal browser

```sh
fastenough page.html
fastenough --no-sandbox https://news.ycombinator.com/
```

`fastenough` (or the shorter `fbrowse`) opens a browser without JavaScript in the terminal: links, forms, history, find, colours and images (real ones with the kitty, iTerm2 or sixel protocols). `g` edits the address, Tab moves between links, Enter follows, Backspace goes back, `q` quits and `?` lists every key. `y` copies the selected text or a link's address through the terminal (`OSC 52`), text can be pasted into the bars and fields, and Shift+drag still selects with the terminal itself. On Linux pages run in a locked engine process, as with `--dump` below; elsewhere web pages need `--no-sandbox` and then run unprotected. It is slow on large pages. A file it cannot show, or a `download` link, goes to your downloads folder while you keep browsing; nothing is overwritten or opened.

### More on `--dump` and `--screenshot`

```sh
fastenough --dump page.html                      # text, with numbered links
echo "<p>Hello</p>" | fastenough --dump -
fastenough --screenshot page.png --full-page page.html
fastenough --dump https://example.com/
```

Pages are shown light by default. `--color-scheme dark` (or `terminal`, to follow the terminal's background; `FASTENOUGH_COLOR_SCHEME` sets the default) asks pages for their dark style, as a browser does under a dark system, and `d` switches in the terminal browser; a page without one stays white. For text mode, `--colors terminal` keeps the terminal's own background and fixes the contrast.

In a terminal `--dump` uses colours and draws images in character cells (`--color`, `--images`, `--columns`). On Linux (x86-64 and ARM64, with Landlock) the page runs in a locked engine process that cannot open files, use the network or start programs. Where there is no such lock (macOS, Windows, older kernels) `fastenough` refuses everything but `about:` unless you add `--no-sandbox`, which runs the page unprotected. The exit status is 0 when the page loaded. `fastenough.driver` offers the same from Python: pages, forms, clicking and history, without a user interface.

## Use it from Python

### Parse HTML from a string or raw bytes

```python
from fastenough import dom

doc = dom.parse("<html><body><p class='intro'>Hello, world!</p></body></html>")
print(doc.body.text_content)

raw = b'<!doctype html><meta charset="windows-1252"><p>Caf\xe9</p>'
decoded = dom.parse_bytes(raw)
print(decoded.character_set, decoded.query_selector("p").text_content)
```

### Query elements with CSS selectors

```python
from fastenough import dom

doc = dom.parse(
    "<main><ul id='nav'><li class='active'>Home</li><li>Docs</li></ul></main>"
)
active = doc.query_selector("#nav > li.active")
items = [el.text_content for el in doc.query_selector_all("main li")]
print(active.text_content, items)
```

### Extract headlines from a news page

```python
from urllib.parse import urljoin

from fastenough import dom

# In practice these bytes come from an HTTP response; pass its Content-Type
# charset as transport_encoding when the server sends one.
page = b"""<!doctype html>
<meta charset="utf-8">
<title>Example News</title>
<main>
  <article class="story top">
    <h2><a href="/2026/12/09/city-council-budget">City council passes \xe2\x82\xac2M budget</a></h2>
    <time datetime="2026-12-09T08:30:00Z">9 Dec, 08:30</time>
    <p class="summary">The vote ended a three-week debate.</p>
  </article>
  <article class="story">
    <h2><a href="/2026/12/09/storm-warning">Storm warning issued for the coast</a></h2>
    <time datetime="2026-12-09T07:10:00Z">9 Dec, 07:10</time>
    <p class="summary">Forecasters expect gusts of up to 110 km/h.</p>
  </article>
  <aside><h2>Newsletter</h2></aside>
</main>
"""

doc = dom.parse_bytes(page)
base = "https://news.example.com/"
for story in doc.query_selector_all("article.story"):
    link = story.query_selector("h2 > a")
    time = story.query_selector("time[datetime]")
    summary = story.query_selector(".summary")
    print(time.get_attribute("datetime"), link.text_content.strip())
    print("   ", urljoin(base, link.get_attribute("href")))
    print("   ", summary.text_content.strip())

top = doc.query_selector("article.story.top h2")
print("Top story:", top.text_content.strip())
```

### Parse stylesheets and compute styles

```python
from fastenough import css, dom

html = """<!doctype html>
<html>
  <head>
    <link rel="stylesheet" href="/styles/theme.css">
    <style>p.lead { color: #336699; margin: 12px 0; }</style>
  </head>
  <body><p class="lead">Styled text</p></body>
</html>
"""
sheets = {
    "https://example.com/styles/theme.css": "body { font-size: 16px; }",
}

doc = dom.parse(html)
extra = css.parse_stylesheet("p { line-height: 1.5; }", origin=css.Origin.AUTHOR)
author_sheets = css.document_stylesheets(
    doc,
    url="https://example.com/index.html",
    loader=sheets.get,
)
resolver = css.StyleResolver(
    user_agent=css.default_stylesheet(),
    author=[*author_sheets, extra],
    viewport=(1280, 720),
)

p = doc.query_selector("p.lead")
style = resolver.computed_style(p)
print(style["font-size"], style["margin-top"], style["line-height"])
```

### Serialize CSS back to text

```python
from fastenough import css, dom

doc = dom.parse("<p>Hello</p>")
sheet = css.parse_stylesheet("p.intro { margin: 0 auto; color: #ff0000; }")
print(css.serialize.serialize_stylesheet(sheet))

resolver = css.StyleResolver(user_agent=css.default_stylesheet(), author=[sheet])
style = resolver.computed_style(doc.query_selector("p"))
print(css.serialize.serialize_computed("font-size", style["font-size"]))
```

### Render HTML to plain or ANSI text

```python
from fastenough import dom, renderer

doc = dom.parse("<h1>Hello</h1><p>Visit <a href='https://example.com'>Example</a>.</p>")
page = renderer.Page(doc)
grid = renderer.TextBackend(columns=40).render(page)
print(grid.to_string(references=True))
```

### See what a slow page is doing

```python
from fastenough import dom, renderer
from fastenough.utils.progress import ProgressCancelled, ProgressLog

log = ProgressLog()
doc = dom.parse("<p>Hello</p>", progress=log)
page = renderer.Page(doc, progress=log)
renderer.TextBackend(columns=40).render(page)
for entry in log.slowest(3):
    print(f"{entry.own:.3f}s {entry.work}")


def stop(event):
    raise ProgressCancelled  # for example when the user presses Stop


try:
    renderer.Page(doc, progress=stop).layout()
except ProgressCancelled:
    print("stopped")
```

`python tools/render.py page.html --text --progress` shows the same on standard error.

### Render a web page to PNG

The layout engine covers block and inline layout, floats, positioning (`relative`, `absolute`, `fixed`, `sticky`) with `z-index` stacking, flexbox, tables and CSS grid, HTML presentational attributes such as `bgcolor`, `width` and `<center>`, and form controls (text inputs, buttons, check boxes, radio buttons, `<select>`, `<textarea>`, file, range and color inputs, `<progress>` and `<meter>`), drawn in the state their attributes describe, and a `<legend>` on the border of its `<fieldset>`. Painting covers backgrounds and gradients, all border styles with rounded corners, outlines, box and text shadows, `opacity`, 2D transforms and inline `<svg>`.

Text uses the bundled Spleen bitmap font by default, so the output is the same on every machine. `renderer.Page(..., fonts=renderer.SystemFontSource())` (or `tools/render.py --fonts system`) uses the installed TrueType and WOFF fonts instead: it matches them as CSS Fonts 4 describes, falls back per character, and draws anti-aliased text.

`Page` takes a `loader`, a function that returns the bytes of a URL (or `None` when it cannot). The page uses it for `<link rel="stylesheet">` sheets and `<img>` images (PNG, JPEG, GIF, WebP and SVG; of an animation the first frame, unless the caller plays it; `srcset` and `<picture>` choose which one); `data:` URLs are decoded without it. `fastenough` never touches the network on its own, so the loader decides where files come from: a dictionary, a directory, a cache, or HTTP.

```python
import pathlib
import tempfile

from fastenough import dom, renderer

# A tiny 2x2 PNG to stand in for real image files.
logo = renderer.encode_png(2, 2, bytes([220, 40, 40, 255] * 4))
files = {
    "https://example.com/site.css": b"body { background: #f5f7fa; font-size: 16px }"
    b" header { display: flex; align-items: center; gap: 8px }"
    b" main { display: grid; grid-template-columns: 1fr 2fr; gap: 8px }"
    b" .card { border: 2px solid #446; padding: 8px; background: white }",
    "https://example.com/logo.png": logo,
}

html = """<!doctype html>
<link rel=stylesheet href=site.css>
<header><img src=logo.png width=32 height=32 alt=Logo><h1>Hello</h1></header>
<main>
  <nav class=card>Sidebar</nav>
  <div class=card>A flex header and a two-column grid, with borders, backgrounds and images.</div>
</main>
"""
page = renderer.Page(
    dom.parse(html),
    viewport_width=480,
    url="https://example.com/",
    loader=files.get,
)

with tempfile.TemporaryDirectory() as tmp:
    # A 480x320 "screenshot" of the viewport.
    viewport = renderer.RasterBackend(480, 320)
    page.paint(viewport)
    renderer.write_png(viewport, pathlib.Path(tmp) / "viewport.png")

    # The whole page, as tall as its content.
    size = page.content_size()
    full = renderer.RasterBackend(480, max(1, int(size.height)))
    page.paint(full)
    renderer.write_png(full, pathlib.Path(tmp) / "full-page.png")

    # Scroll down 100 CSS pixels before painting.
    scrolled = renderer.RasterBackend(480, 200)
    page.paint(scrolled, scroll_y=100)
```

To render a live page, give `Page` a loader that fetches over HTTP, for example with the standard library:

```py
import urllib.request

from fastenough import dom, renderer


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.read()
    except OSError:
        return None  # the image or stylesheet is skipped, alt text shows instead


url = "https://example.com/"
page = renderer.Page(
    dom.parse_bytes(fetch(url)), viewport_width=1024, url=url, loader=fetch
)
buf = renderer.RasterBackend(1024, 768)
page.paint(buf)
renderer.write_png(buf, "example.png")
```

`tools/render.py` in the repository does the same from the command line for local files: `python tools/render.py page.html --png page.png --full-page`.

### Render a web page to the terminal, images included

The text backend lays the page out on a character grid. Images become character-cell art: `images=` picks `"halfblocks"` (the default), `"quadrants"`, `"sextants"`, `"braille"` or `"ascii"` (the default with `ascii=True`), and `to_ansi()` writes the colors as escape sequences at the depth your terminal supports (`"truecolor"`, `"256"`, `"16"` or `"none"`).

```python
from fastenough import dom, renderer
from fastenough.renderer import terminal

photo = bytes(
    channel
    for y in range(32)
    for x in range(64)
    for channel in (x * 4, y * 8, 160, 255)
)
files = {"https://example.com/photo.png": renderer.encode_png(64, 32, photo)}
page = renderer.Page(
    dom.parse("<h1>Gallery</h1><p><img src=photo.png alt=Photo> A gradient.</p>"),
    url="https://example.com/",
    loader=files.get,
)

grid = renderer.TextBackend(columns=60, images="halfblocks").render(page)
ansi = grid.to_ansi("256")  # print(ansi) shows the page with colors
plain = renderer.TextBackend(columns=60, ascii=True).render(page).to_string()

# Real pixels for terminals with a graphics protocol: "kitty" (kitty, Ghostty,
# WezTerm, Konsole), "iterm2" (iTerm2, WezTerm) or "sixel" (foot, xterm,
# Windows Terminal, mlterm). The image replaces its cell art.
data = terminal.grid_to_terminal(grid, protocol="kitty", depth="truecolor")
assert b"\x1b_G" in data  # kitty graphics escape sequences
print(len(grid.images), "image placed at row", grid.images[0].row)
```

To show it, write the bytes to the terminal. `fastenough` does not detect what your terminal supports; pick the protocol yourself (the `fastenough` terminal shell does it for itself). For sixel, pass the terminal's cell size in pixels as `cell_size=`.

```py
import sys

sys.stdout.buffer.write(terminal.grid_to_terminal(grid, protocol="kitty"))
sys.stdout.buffer.write(b"\n")

# Or the whole page as one picture (a "pixel mode" screenshot in the terminal):
buf = renderer.RasterBackend(640, 480)
page.paint(buf)
sys.stdout.buffer.write(terminal.encode_kitty(buf.to_image(), columns=80, rows=30))
```

From the command line: `python tools/render.py page.html --text --images braille --ansi 256`, or `--terminal kitty` (`iterm2`, `sixel`), or `--terminal kitty --pixel` for one picture of the page.

### Render a live page

`fastenough.net` fetches the document and its stylesheets and images. A web page cannot read your local files through them. A `Session` keeps cookies (third-party ones are blocked) and an in-memory HTTP cache for as long as it lives.

```py
from fastenough import dom, net, renderer

session = net.Session()
response = session.fetch("https://example.com/")
document = dom.parse_bytes(response.body, transport_encoding=response.charset)
page = renderer.Page(document, url=response.url, loader=session.loader(response.url))
print(renderer.TextBackend(columns=72).render(page).to_string())
```

Or from a checkout: `python tools/render.py https://example.com/ --png page.png --progress`.

## What is not there yet

- Image formats other than PNG (and APNG), JPEG, GIF, WebP, BMP and SVG; video
- Text shaping (Arabic joining, Indic reordering), bidirectional text, variable CFF2 fonts, WOFF2 and colour emoji
- Painting of `filter` and `mask` (icons drawn with `mask-image` show as plain boxes), and 3D transforms
- Grid `subgrid`, vertical writing modes, fragmentation (paged output)
- A full desktop browser: the Wayland window (`--shell wayland`) has no bookmarks or primary selection, and there is no X11, macOS or Windows window
- JavaScript engine (`js`). The parser already has the hooks one needs: `dom.Parser(host=...)` stops at scripts, and `Document.write` works from them. DOM events and `MutationObserver` are there too.
- Keeping cookies or the cache on disk
- A sandbox on macOS and Windows, and one engine process per site (today it is one per page). Calling the library directly runs the engine inside your process, so treat pages you do not trust with care, or use `fastenough.sandbox.SandboxPages`. Text output is safe to print to a terminal since 0.4.0

The other UI shells (`macos`, `windows`, `android`) are placeholders. On Linux `fastenough` runs the terminal shell by default; `fastenough --shell wayland [URL]` opens a window, a pure Python Wayland client with tabs, downloads, Ctrl+S or "Save page as" in the menu to save the page, and a right-click menu (also the Menu key and Shift+F10) that saves images and links and copies their addresses ([keys and limits](https://github.com/arifwn/fast-enough-browser/blob/master/docs/modules/ui.md#the-wayland-shell)).

## Documentation

- [Design overview and architecture](https://github.com/arifwn/fast-enough-browser/blob/master/docs/README.md)
- [Public API reference](https://github.com/arifwn/fast-enough-browser/blob/master/docs/api.md)
- [Contributing guide](https://github.com/arifwn/fast-enough-browser/blob/master/CONTRIBUTING.md)
- [Changelog](https://github.com/arifwn/fast-enough-browser/blob/master/CHANGELOG.md)

## License

`fastenough` is licensed under the [Mozilla Public License 2.0](https://github.com/arifwn/fast-enough-browser/blob/master/LICENSE).

Bundled WHATWG specification material (the user-agent stylesheet and encoding tables) is licensed under the BSD 3-Clause License, and the bundled Spleen bitmap font is licensed under the BSD 2-Clause License; see [THIRD_PARTY_NOTICES](https://github.com/arifwn/fast-enough-browser/blob/master/THIRD_PARTY_NOTICES).
