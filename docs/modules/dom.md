# `fastenough.dom`

## Purpose

Parse HTML into a structured, mutable document tree and provide a browser-style API to query and manipulate it. The module should be useful on its own in any Python project (scraping, templating checks, HTML cleanup, tests), and it should be the tree that a JavaScript engine manipulates through `webapi`.

## Scope

In scope:

- An HTML parser that follows the WHATWG HTML parsing algorithm (tokenizer and tree builder), including error recovery, so that the result matches what browsers produce for the same input.
- Encoding sniffing for byte input (BOM, `<meta charset>`, transport hint from the caller).
- The node tree: `Node`, `Document`, `DocumentType`, `Element`, `Text`, `Comment`, `DocumentFragment`, attributes.
- Tree traversal and mutation (append, insert, remove, replace, clone).
- Queries with CSS selectors (`query_selector`, `query_selector_all`, `matches`, `closest`) using `css.selectors`.
- Convenience accessors: `children`, `text_content`, `attributes`, `class_list`, `id`, `get_element_by_id`, and similar.
- The event model: `Event`, event targets, capture and bubble dispatch. No event *sources* (input, timers, network); those belong to the page driver.
- Serialization back to HTML (`outer_html`, `inner_html`) following the HTML fragment serialization algorithm.
- Fragment parsing (`inner_html` setter).
- Mutation notifications, so that `css`/`renderer` can invalidate styles and layout, and `webapi` can implement `MutationObserver`.

Out of scope:

- Fetching anything. `<script src>`, `<link rel=stylesheet>` and `<img src>` are reported to the caller, never loaded by `dom`.
- Running scripts. The parser exposes the hook points where a driver must run a script (and may insert content via `document.write`), but has no knowledge of JavaScript.
- Style computation and layout (`css`, `renderer`).
- XML/XHTML parsing and SVG/MathML beyond what the HTML parser needs to build foreign elements. Possible later additions.

## Dependencies

- Python standard library.
- `fastenough.utils`.
- `fastenough.css.selectors` for selector parsing and matching. `dom` elements implement the element protocol that `css` defines.

Must not import `js`, `webapi`, `net`, `renderer` or `ui`. `tests/test_dependencies.py` enforces both rules.

### Why not an existing parser

`dom` used to depend on `lxml` (with `cssselect` for selectors). They were removed because `lxml` is a C extension (against [ADR 0002](../adr/0002-pure-python-and-dependency-policy.md), and it needs a wheel for every Python version and platform), because libxml2's HTML parser follows HTML 4-era rules rather than the WHATWG algorithm, so its trees differ from browsers on malformed markup, and because a DOM that JavaScript manipulates needs node identity, mutation hooks and events that lxml trees do not provide. `html5lib`, the pure Python HTML5 parser, has been unmaintained since 2020, but its test data (html5lib-tests) is maintained separately and is the conformance target for our own parser.

## Public API sketch

Illustrative, not final. The Python API uses snake_case. The spec's camelCase names (`querySelector`, `textContent`, ...) are exposed to JavaScript by `webapi`, not by `dom`.

```python
from fastenough import dom

document = dom.parse(html_text)  # str input
document = dom.parse_bytes(raw, encoding_hint="utf-8")
fragment = dom.parse_fragment("<li>a</li><li>b</li>", context="ul")

el = document.query_selector("main > p.intro")  # Element or None
items = document.query_selector_all("ul li")  # list[Element], document order

el.tag_name  # "p"
el.id  # "" if absent
el.class_list  # ClassList (a set-like view that writes back to the class attribute)
el.attributes  # mapping-like view of attributes
el.get_attribute("href")
el.set_attribute("data-x", "1")
el.children  # element children only
el.child_nodes  # all child nodes
el.text_content  # concatenated text of descendants
el.parent, el.next_sibling, el.previous_sibling

new = document.create_element("span")
new.append(document.create_text_node("hi"))
el.append(new)
new.remove()

el.inner_html = "<b>bold</b>"
html_out = document.outer_html


def on_click(event): ...


el.add_event_listener("click", on_click)
el.dispatch_event(dom.Event("click", bubbles=True))
```

Parser hooks for a page driver (illustrative):

```python
class ParserClient(Protocol):
    # parser paused before running a script
    def on_script(self, script: Element) -> None: ...

    # link/img/style discovered
    def on_subresource(self, element: Element) -> None: ...


parser = dom.Parser(client=my_driver)
parser.feed(chunk)  # incremental parsing for streamed responses
parser.close()
document = parser.document
```

## Internal structure (planned)

```
fastenough/dom/
  __init__.py        public API: parse, parse_bytes, parse_fragment, Parser, node classes, Event
  nodes.py           Node, Document, Element, Text, Comment, DocumentFragment, DocumentType
  attributes.py      attribute storage, ClassList
  elements.py        element categories shared by parser, serializer and fragment parsing
  events.py          Event, EventTarget, dispatch
  mutation.py        mutation records and observer registry
  serialize.py       HTML serialization
  html/
    tokenizer.py     WHATWG tokenizer state machine
    entities.py      named character references
    treebuilder.py   insertion modes, active formatting elements, adoption agency
    encoding.py      encoding sniffing
```

Paths are relative to `src/`. Today `parser.py` holds the interim tree builder that will become `html/treebuilder.py`.

The named character reference table is the standard library's `html.entities.html5` dictionary (2,231 entries: the WHATWG table, including the 106 legacy names that are valid without a trailing semicolon). `entities.py` only exposes that dictionary, so the table does not need to be generated from `entities.json` or shipped as package data.

## Standalone usage

```python
from fastenough import dom

doc = dom.parse(open("page.html", encoding="utf-8").read())
for a in doc.query_selector_all("a[href]"):
    print(a.get_attribute("href"), a.text_content.strip())
```

## Current state

Pure Python, standard library only.

- `dom.parse(html)` returns a `Document`; `dom.parse_fragment(html, context="body")` returns a `DocumentFragment`. Each call uses a new parser, so parsing is thread-safe.
- `html/` (roadmap step 5a): `tokenizer.py` is a pure Python implementation of the WHATWG tokenizer state machine, with the spec's states and state names, including the character reference states. `Tokenizer(text)` is iterable and yields `StartTag` (with `name`, `attributes` in source order with duplicates dropped, and `self_closing`), `EndTag`, `Character`, `Comment` and `Doctype` (`name`, `public_id`, `system_id`, `force_quirks`; missing values are `None`) tokens. Adjacent character data is merged into one `Character` token, and runs of ordinary characters are consumed in one step in every state where long runs occur: text, comments and bogus comments, tag and attribute names, attribute values, DOCTYPE names and identifiers, CDATA sections and the RCDATA, RAWTEXT and script data states. The text, comment, attribute, tag and DOCTYPE buffers collect their pieces in a list and join once when the token is emitted, so a long run is linear rather than quadratic (step 5c). Parsing can be paused between tokens: the tree builder sets `state` (for RCDATA, RAWTEXT, script data and PLAINTEXT), `last_start_tag` (for "appropriate end tag" checks) and `allow_cdata` (true only in foreign content). Only the states that start a content mode (`DATA`, `RCDATA`, `RAWTEXT`, `SCRIPT_DATA`, `PLAINTEXT`, `CDATA_SECTION`) can be entered from outside; setting an internal state raises `ValueError`. Parse errors go to the optional `on_error(code)` callback using the spec's error names and never stop tokenization; no input string makes it raise. CR LF and lone CR are normalized to LF. Named character references come from `html/entities.py`, which exposes the standard library's `html.entities.html5` table; the longest-match lookup only reads the next `MAX_NAMED_REFERENCE_LENGTH` characters, never the rest of the input. Ordinary simple tags are matched by a whole-tag fast path that falls back to the state machine for references, NULLs, duplicate attributes and other unusual markup.
- The tokenizer drives the tree builder in `parser.py` (roadmap step 5b). It also keeps the historical handling of `<?` as a bogus comment, which is what browsers and the vendored html5lib tokenizer suite do; the live standard's newer processing-instruction states (13.2.5.72-76) are not implemented.
- `parser.py`: iterates over the tokenizer's tokens and builds a simplified version of the WHATWG tree construction algorithm: implicit `html`/`head`/`body`, head-only elements placed in `<head>`, void elements, the self-closing flag ignored on non-void elements, and the common implied end tags (`p`, `li`, `dd`/`dt`, headings, table rows and cells, `option`), using the spec's element scopes. After inserting an element it puts the tokenizer into the right content mode and sets `last_start_tag`: RCDATA for `title`/`textarea`, RAWTEXT for `style`/`xmp`/`iframe`/`noembed`/`noframes`, script data for `script` and PLAINTEXT for `plaintext` (`noscript` is parsed as markup because scripting is disabled). It ignores U+0000 in body text and drops the LF immediately after `<pre>`, `<listing>` and `<textarea>`.
- Fragment parsing is an approximation built on the same tree builder: it creates the implicit `html`/`head`/`body`, puts a container standing in for the context element on the stack, and moves the container's children into the returned fragment. The tokenizer starts in the context element's state, as "Parsing HTML fragments" says. Because `last_start_tag` is not set in the fragment case, an end tag matching the context element stays text. The context element's attributes, form owner and namespace are not modelled, `noscript` is parsed as markup, and there is no form pointer, adoption agency, foster parenting or implicit `<tbody>`.
- Not implemented yet: the adoption agency algorithm (misnested formatting elements such as `<b><i></b></i>`), foster parenting, implicit `<tbody>`, foreign content (SVG/MathML), encoding sniffing. Insertion modes and quirks mode are also missing, so trees for badly nested markup and documents with a non-`html` doctype can differ from browsers.
- Conformance baseline: the html5lib-tests tree-construction suite is vendored at commit `9329e64` (the last upstream commit before the directory moved to web-platform-tests) under `tests/data/html5lib-tests/`. It collects 1,796 cases: 919 pass, 865 are expected failures (grouped by cause in `tests/dom/conformance/expected_failures.txt`; none of them raise an exception, and stray end tags before `<body>` no longer crash the parser) and 12 are skipped because scripting is not supported.
- Tokenizer conformance: the vendored tokenizer suite (same commit) collects 7,032 cases after expanding `initialStates`. All of them pass, so `tests/dom/conformance/tokenizer_expected_failures.txt` is empty. The runner compares tokens (adjacent `Character` tokens coalesced) and parse-error codes in order, ignoring line and column. `xmlViolation.test` is excluded because it tests the XML coercion rules, which the tokenizer does not implement.
- Benchmark (`tools/bench_parse.py`, best of 5, development machine): `dom.parse` of the 1 MB synthetic page takes 0.84-0.91 s and of the 1 MB content page (many references, comments and inline scripts) 0.34 s. The synthetic page was 0.67-0.73 s with the stdlib `html.parser` before step 5b, so it is about 1.2-1.4x and inside the 2x budget; the content page did not exist before. The tokenizer alone takes 0.40 s (2.5 MB/s) on the synthetic page and 0.52 s (1.9 MB/s) on the content page, down from 0.54 s and 1.20 s with the old per-character tokenizer. The 76 KB of concatenated tree-construction `#data` sections parse in 0.013 s (5.8 MB/s) and tokenize in 0.033 s. Absolute times depend on the machine; compare ratios.
- `nodes.py`: `Node`, `ParentNode`, `Document`, `DocumentFragment`, `DocumentType`, `Element`, `CharacterData`, `Text`, `Comment`, using `__slots__`. There is exactly one Python object per node. A `DocumentType` has `name`, `public_id` and `system_id` (empty strings when absent, as in the DOM Standard). Elements provide `query_selector`/`query_selector_all`/`matches` (via `css.selectors`), `tag_name`, `attributes` (read-only mapping), `get_attribute`/`set_attribute`/`has_attribute`/`remove_attribute`, `id`, `class_list`, `children`, `child_nodes`, parent and sibling accessors and `text_content`. Tree mutation is `append`, `insert_before`, `replace_child`, `replace_with`, `remove` and `clone(deep=False)`; `Document` adds `create_element`, `create_text_node`, `create_comment` and `create_document_fragment`. Inserting a `DocumentFragment` inserts its children in order and leaves it empty; validation happens before any mutation, so a failed insertion changes neither the tree nor the fragment. Invalid tree operations (cycles, a reference that is not a child, a second document element or doctype, a doctype after the document element, a doctype outside a document, text in a document) raise `HierarchyRequestError`, a `ValueError` subclass.
- `serialize.py`: the HTML fragment serialization algorithm. `Element.inner_html` and `Element.outer_html`, `DocumentFragment.inner_html` and `Document.outer_html` serialize through it. Void elements get no end tag and their children are not serialized; text in raw text parents is written literally; everything else escapes `&`, U+00A0, `<` and `>` (and `"` in attribute values, which are always double-quoted). Comments and doctypes are serialized as `<!--data-->` and `<!DOCTYPE name>` (doctype ids are not part of the HTML serialization), attributes keep their stored order, and no leading newline is added for `pre`/`textarea`/`listing` (the current spec has no such step).
- `elements.py` holds the element categories shared by the parser, serializer and fragment parsing (`VOID_ELEMENTS`, `RAW_TEXT_ELEMENTS`, and the tokenizer-mode sets `RCDATA_ELEMENTS`, `RAWTEXT_ELEMENTS`, `SCRIPT_DATA_ELEMENTS`, `PLAINTEXT_ELEMENTS`).
- `attributes.py`: `ClassList`, a live set-like view of an element's `class` attribute, with `add`, `remove`, `toggle` and `replace`. Reads and writes always go through the attribute.
- The public API uses PEP 8 snake_case, and `DOMLoader` was removed in favor of `parse()`.

## Roadmap

1. ~~Native node tree and pure Python parsing, dropping `lxml` and `cssselect`.~~ Done (node tree and an interim parser; the WHATWG tokenizer replaced `html.parser` in step 5b).
2. ~~Settle the public names and add the rest of the basic tree API: `insert_before`, `replace_with`, `clone`, `create_element`, a live `ClassList`.~~ Done (snake_case names, `DOMLoader` removed, `HierarchyRequestError` added).
3. ~~**Serialization and fragment parsing** (`outer_html`, `inner_html`).~~ Done (HTML fragment serialization algorithm, `DocumentFragment`, `parse_fragment`, `inner_html` setter).
4. ~~**Conformance harness.** Vendor html5lib-tests and run the tree-construction suite against the current parser with an expected-failures list, so the gap is measured before the parser is replaced.~~ Done (tree-construction suite vendored, baseline recorded in `tests/dom/conformance/expected_failures.txt`).
5. **WHATWG tokenizer.**
   - 5a. ~~**WHATWG tokenizer, tested against the tokenizer suite.**~~ Done (`dom/html/tokenizer.py`, `dom/html/entities.py`; all 7,032 suite cases pass).
   - 5b. ~~**Switch the tree builder from `html.parser` to the new tokenizer.** Wire `dom/html/tokenizer.py` into `parser.py`, including the state switches for RCDATA, RAWTEXT, script data and PLAINTEXT, `last_start_tag` and the foreign-content CDATA flag.~~ Done (`parser.py` iterates over tokenizer tokens, sets the content modes and fragment initial state, records doctype ids, and handles the NULL and `<pre>`/`<listing>`/`<textarea>` newline rules).
   - 5c. ~~**Make the tokenizer linear time on long runs.**~~ Done (run fast paths for comments, attribute values, tag and attribute names, DOCTYPE names and identifiers, CDATA and the script data escaped states; text, comment, attribute, tag and DOCTYPE buffers are assembled once per token; the named character reference lookup reads a bounded slice instead of the rest of the input).
6. **Full tree builder.** Insertion modes, active formatting elements, adoption agency algorithm, foster parenting, foreign content.
7. **Events and mutation observers.**
8. **Incremental parsing and script hooks** for the page driver, including `document.write`.

## Testing

General conventions are in [../testing.md](../testing.md).

- Unit tests under `tests/dom/` as today.
- Conformance: the [html5lib-tests](https://github.com/html5lib/html5lib-tests) tokenizer and tree-construction suites, vendored as data files under `tests/data/` with their license, run as parametrized pytest cases. Known failures are tracked as an explicit expected-failure list, so progress is measurable. Both runners live in `tests/dom/conformance/` (`test_tree_construction.py` and `test_tokenizer.py`); run them with `pytest -m conformance`. After an intentional tree-builder change regenerate its list with `.venv/bin/python tools/update_html5lib_expected_failures.py` and review the diff. The tokenizer list (`tokenizer_expected_failures.txt`) is maintained by hand and is currently empty.
- A small benchmark, `tools/bench_parse.py`, measures `dom.parse` (and, with `--tokenizer`, the tokenizer alone) on a deterministic 1 MB synthetic page, a deterministic 1 MB content-heavy page (references, comments and inline scripts), and the concatenated tree-construction `#data` inputs, best of 5. It is a script, not part of the test run.

## Open questions

- **Memory layout.** The node classes use `__slots__`. Measure on large documents before considering a more compact array-based representation.
- **Sibling lookup cost.** Sibling accessors find the node's index in `parent.child_nodes`, which is O(n). Fine for now; linked sibling pointers are the usual fix if profiling shows it matters.
- **Thread safety.** Document that a document is not thread-safe and must be used from one thread at a time, like browser DOMs.
- **Namespaces.** How much of SVG/MathML foreign content to support in the first tree builder.
