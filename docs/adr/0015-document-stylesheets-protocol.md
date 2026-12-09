# 0015. Document stylesheets protocol

- Status: Accepted
- Date: 2026-12-09

## Context

`fastenough.css` must not import `fastenough.dom` (ADR 0003). Selector matching already crosses that boundary through the element protocol in `fastenough.css.selectors`, which `Selector.select` also accepts on a document-like root via `element_children()`.

To collect a document's own `<style>` and `<link rel=stylesheet>` stylesheets in `css.document_stylesheets`, the CSS layer needs two additional pieces of information from the tree without importing `dom`:

1. The document's character encoding as the environment encoding for linked stylesheets (CSS Syntax 3 §3.2).
2. The DOM "child text content" of a `<style>` element (HTML "update a style block": the concatenated data of the element's direct `Text` children only, in order). For parser-built HTML `<style>` elements (RAWTEXT), `child_text_content` and `text_content` agree, because the parser cannot insert child elements inside `<style>`. They differ for a mutated HTML `<style>` tree or an SVG `<style>` element with element children (such as `<desc>`).

## Decision

1. **Document root protocol.** The root object passed to `css.document_stylesheets` implements:
   - `element_children() -> Iterable[Element]`: already part of the selector root protocol.
   - `character_set: str` (optional): the document's canonical encoding name, used as the fallback environment encoding for `<link>` stylesheets. When absent or `None`, it defaults to `"UTF-8"`.

2. **Optional `child_text_content` element property.** The element protocol gains an optional `child_text_content: str` property representing the DOM "child text content" (concatenated data of direct `Text` children only, in order). `css.document_stylesheets` reads `getattr(element, "child_text_content", _MISSING)` and falls back to `text_content` only when `child_text_content` is absent (not when it is `""`), and to `""` when both are absent.

3. **What `dom` implements.** `dom.Document` already provides `element_children()` and `character_set`. `dom.ParentNode` (inherited by `Element`, `Document` and `DocumentFragment`) adds the `child_text_content` property.

## Consequences

- `fastenough.css` remains completely independent of `fastenough.dom`, and any third-party tree implementing the protocol can use `css.document_stylesheets`.
- Mutated `<style>` elements and SVG `<style>` elements with nested child elements do not accidentally parse descendant element text as CSS.
- Existing fake element classes in tests that only define `text_content` continue to work via the fallback.
