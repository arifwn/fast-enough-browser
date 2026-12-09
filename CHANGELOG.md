# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
