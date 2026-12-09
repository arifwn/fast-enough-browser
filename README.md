# fastenough

A pure Python HTML parser, DOM tree, and CSS engine with **no runtime dependencies outside the Python standard library**.

`fastenough` is part of an in-progress web browser. Today it ships the HTML/DOM, CSS, and rendering subsystems (`fastenough.dom`, `fastenough.css`, `fastenough.renderer`, and `fastenough.utils`).

## Installation

Requires Python 3.11 or newer (every CPython version the Python Software Foundation still supports):

```sh
pip install fastenough
```

## Examples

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

### Render HTML to an RGBA buffer and PNG

```python
import pathlib
import tempfile

from fastenough import dom, renderer

doc = dom.parse("<body style='background:#f5f7fa'><h1>Hello</h1><p>World</p></body>")
page = renderer.Page(doc, viewport_width=320)
buf = renderer.RasterBackend(320, 120)
page.paint(buf)
with tempfile.TemporaryDirectory() as tmp:
    out = pathlib.Path(tmp) / "page.png"
    renderer.write_png(buf, out)
    assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
```

## What is not there yet

- `<img>` image decoding and terminal image encoders (`renderer` steps 1c–1d)
- JavaScript engine (`js`)
- Networking (`net`)
- Presentational HTML hints

The `feb` command and platform UI shells (`terminal`, `gnome`, `macos`, `windows`, `android`) are placeholders that print `"not implemented yet"`.

## Documentation

- [Design overview and architecture](https://github.com/arifwn/fast-enough-browser/blob/master/docs/README.md)
- [Public API reference](https://github.com/arifwn/fast-enough-browser/blob/master/docs/api.md)
- [Contributing guide](https://github.com/arifwn/fast-enough-browser/blob/master/CONTRIBUTING.md)
- [Changelog](https://github.com/arifwn/fast-enough-browser/blob/master/CHANGELOG.md)

## License

`fastenough` is licensed under the [Mozilla Public License 2.0](https://github.com/arifwn/fast-enough-browser/blob/master/LICENSE). Release `0.0.1` on PyPI was a name reservation under `GPL-3.0-only`.

Bundled WHATWG specification material (the user-agent stylesheet and encoding tables) is licensed under the BSD 3-Clause License, and the bundled Spleen bitmap font is licensed under the BSD 2-Clause License; see [THIRD_PARTY_NOTICES](https://github.com/arifwn/fast-enough-browser/blob/master/THIRD_PARTY_NOTICES).
