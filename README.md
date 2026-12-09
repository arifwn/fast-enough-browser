# fastenough

A pure Python HTML parser, DOM tree, and CSS engine with **no runtime dependencies outside the Python standard library**.

`fastenough` is part of an in-progress web browser. Today it ships the HTML/DOM and CSS subsystems (`fastenough.dom`, `fastenough.css`, and `fastenough.utils.encoding`) as standalone, typed libraries.

## Installation

Requires Python 3.15 or newer:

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

## What is not there yet

- Layout, painting, and rendering (`renderer`)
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

Bundled WHATWG specification material (the user-agent stylesheet and encoding tables) is licensed under the BSD 3-Clause License; see [THIRD_PARTY_NOTICES](https://github.com/arifwn/fast-enough-browser/blob/master/THIRD_PARTY_NOTICES).
