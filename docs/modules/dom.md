# `fastenough.dom`

See also the [implementation notes](dom-notes.md) of each finished step.

## Purpose

Parse HTML into a structured, mutable document tree and provide a browser-style API to query and manipulate it. The module should be useful on its own in any Python project (scraping, templating checks, HTML cleanup, tests), and it should be the tree that a JavaScript engine manipulates through `webapi`.

## Scope

In scope:

- An HTML parser that follows the WHATWG HTML parsing algorithm (tokenizer and tree builder), including error recovery, so that the result matches what browsers produce for the same input.
- Encoding sniffing for byte input (BOM, `<meta charset>`, transport hint from the caller).
- The node tree: `Node`, `Document`, `DocumentType`, `Element`, `Text`, `Comment`, `DocumentFragment`, attributes.
- Tree traversal and mutation (append, insert, remove, replace, clone).
- Queries with CSS selectors (`query_selector`, `query_selector_all`, `matches`, `closest`) using `css.selectors`. An element's query scopes to that element (`:scope` and a top-level `&` match it); a document or fragment query passes no scope.
- Convenience accessors: `children`, `text_content`, `child_text_content`, `attributes`, `class_list`, `id`, `get_element_by_id`, and similar.
- The event model: `Event`, event targets, capture and bubble dispatch. No event *sources* (input, timers, network); those belong to the page driver.
- Serialization back to HTML (`outer_html`, `inner_html`) following the HTML fragment serialization algorithm.
- Fragment parsing (`inner_html` setter).
- Mutation notifications, so that `css`/`renderer` can invalidate styles and layout, and `webapi` can implement `MutationObserver`.

Out of scope:

- Fetching anything. `<script src>` and `<img src>` are reported to the caller, never loaded by `dom`; `<link rel=stylesheet>` and `<style>` are collected by `css.document_stylesheets` through a caller-supplied loader.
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
document = dom.parse_bytes(raw, transport_encoding="utf-8")
document.character_set  # canonical encoding name, e.g. "UTF-8"
fragment = dom.parse_fragment("<li>a</li><li>b</li>", context="ul")

el = document.query_selector("main > p.intro")  # Element or None
items = document.query_selector_all("ul li")  # list[Element], document order

el.tag_name  # "p"
el.namespace_uri  # HTML_NAMESPACE for parsed elements, SVG_NAMESPACE and so on
el.id  # "" if absent
el.class_list  # ClassList (a set-like view that writes back to the class attribute)
el.attributes  # mapping-like view of attributes
el.get_attribute("href")
el.set_attribute("data-x", "1")
el.children  # element children only
el.child_nodes  # all child nodes
el.text_content  # concatenated text of descendants
el.parent, el.next_sibling, el.previous_sibling

template = document.query_selector("template")
template.content  # DocumentFragment with the template's parsed children

new = document.create_element("span")
new.append(document.create_text_node("hi"))
el.append(new)
new.remove()

svg = document.create_element_ns(dom.SVG_NAMESPACE, "foreignObject")  # case kept
svg.set_attribute_ns(dom.XLINK_NAMESPACE, "xlink:href", "#shape")
svg.get_attribute_ns(dom.XLINK_NAMESPACE, "href")  # "#shape"
svg.attribute_namespace_uri("xlink:href")  # XLINK_NAMESPACE

el.inner_html = "<b>bold</b>"
html_out = document.outer_html


def on_click(event): ...


el.add_event_listener("click", on_click)
el.dispatch_event(dom.Event("click", bubbles=True))

controller = dom.AbortController()
el.add_event_listener("input", on_click, once=True, signal=controller.signal)
controller.abort()


def on_records(records, observer):
    for record in records:
        print(record.type, record.target)


observer = dom.MutationObserver(on_records)
observer.observe(document, subtree=True, child_list=True, attributes=True)
el.set_attribute("data-x", "2")
document.notify_mutation_observers()  # or a host's microtask hook
```

Incremental parsing and script hooks ([ADR 0033](../adr/0033-incremental-parsing-and-script-hooks.md)):

```python
class Host:  # a dom.ScriptHost
    def fetch(self, script):
        script.ready(load(script.url))  # now or later; or script.fail()

    def execute(self, script):
        run(script.result)  # may call document.write()


parser = dom.Parser(host=Host(), url=page_url)
parser.feed_bytes(chunk)  # or parser.feed(text)
parser.close()
parser.blocking_script  # the script it waits for, or None
parser.finish_loading()  # "complete", once what delays load has loaded
```

## Internal structure (planned)

```
fastenough/dom/
  __init__.py        public API: parse, parse_bytes, parse_fragment, Parser, node classes, Event
  nodes.py           Node, Document, Element, TemplateElement, Text, Comment, DocumentFragment, DocumentType
  namespaces.py      namespace URI constants (HTML, SVG, MathML, xlink, xml, xmlns)
  attributes.py      attribute storage, ClassList
  elements.py        element categories shared by parser, serializer and fragment parsing
  events.py          Event, EventTarget, dispatch, activation hook
  abort.py           AbortController, AbortSignal
  errors.py          the DOMException classes
  mutation.py        MutationObserver, records, "queue a mutation record"
  _agent.py          per-thread state: pending observers, hooks, exception reporter
  serialize.py       HTML serialization
  html/
    tokenizer.py     WHATWG tokenizer state machine
    parser.py        Parser, parse, parse_bytes, document.write, readiness
    scripting.py     prepare the script element, Script, ScriptHost
    entities.py      named character references
    treebuilder.py   insertion modes, active formatting elements, adoption agency
    encoding.py      encoding sniffing
```

Paths are relative to `src/`. `html/treebuilder.py` holds the tree construction stage: the insertion modes, the stack of open elements, the list of active formatting elements, the adoption agency algorithm, foster parenting, the stack of template insertion modes, the tree construction dispatcher with the foreign content rules, and the fragment parsing setup.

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

**Incremental parsing** (roadmap step 8, [ADR 0033](../adr/0033-incremental-parsing-and-script-hooks.md)): `dom.Parser` parses input in chunks cut anywhere, with the same result as `parse`/`parse_bytes`; with a `ScriptHost` it prepares parser-inserted scripts, stops at parser-blocking ones, runs `document.write` at the insertion point, and runs `defer` scripts, `readystatechange` and `DOMContentLoaded` in the standard's order (`Document.ready_state`). `tests/dom/test_streaming.py` checks every html5lib tree-construction case and large pages one character at a time, at random sizes and whole.

**Progress** ([ADR 0020](../adr/0020-progress-reports-and-cancellation.md)): `parse` and `parse_bytes` take `progress=` and report `parse-document`, counted in characters, with `resource=None`. `parse_bytes` includes the decoding, and reports a second piece of work when a `<meta>` changes the encoding. `parse_fragment` and `inner_html` report nothing. There are no steps while the input is preprocessed and while one run of text, comment or script is read as a whole (0.4 s for 2 MB of script).

- `dom.parse(html)` returns a `Document`; `dom.parse_bytes(data, *, transport_encoding=None, default_encoding="windows-1252")` sniffs and decodes byte input (HTML §13.2.3: BOM, `transport_encoding`, 1024-byte prescan for `<meta charset>`/`<meta http-equiv="content-type">` and XML declaration, `default_encoding`; frameset-parent and frequency-based autodetection are out of scope) and re-parses at most once if a `<meta>` declares a different encoding while confidence is tentative; `dom.parse_fragment(html, context="body")` returns a `DocumentFragment`. `Document.character_set` stores the canonical encoding name (`"UTF-8"` for `dom.parse(str)` and fragments). Each call uses a new parser, so parsing is thread-safe.
- `html/` (roadmap step 5a): `tokenizer.py` is a pure Python implementation of the WHATWG tokenizer state machine, with the spec's states and state names, including the character reference states. `Tokenizer(text)` is iterable and yields `StartTag` (with `name`, `attributes` in source order with duplicates dropped, and `self_closing`), `EndTag`, `Character`, `Comment` and `Doctype` (`name`, `public_id`, `system_id`, `force_quirks`; missing values are `None`) tokens. Adjacent character data is merged into one `Character` token, and runs of ordinary characters are consumed in one step in every state where long runs occur: text, comments and bogus comments, tag and attribute names, attribute values, DOCTYPE names and identifiers, CDATA sections and the RCDATA, RAWTEXT and script data states. The text, comment, attribute, tag and DOCTYPE buffers collect their pieces in a list and join once when the token is emitted, so a long run is linear rather than quadratic (step 5c). Parsing can be paused between tokens: the tree builder sets `state` (for RCDATA, RAWTEXT, script data and PLAINTEXT), `last_start_tag` (for "appropriate end tag" checks) and `allow_cdata` (true only in foreign content). `has_cdata_marker` is true when the input contains a CDATA section start marker, so the tree builder can leave `allow_cdata` alone for input that cannot need it. Only the states that start a content mode (`DATA`, `RCDATA`, `RAWTEXT`, `SCRIPT_DATA`, `PLAINTEXT`, `CDATA_SECTION`) can be entered from outside; setting an internal state raises `ValueError`. Parse errors go to the optional `on_error(code)` callback using the spec's error names and never stop tokenization; no input string makes it raise. CR LF and lone CR are normalized to LF. Named character references come from `html/entities.py`, which exposes the standard library's `html.entities.html5` table; the longest-match lookup only reads the next `MAX_NAMED_REFERENCE_LENGTH` characters, never the rest of the input. Ordinary simple tags are matched by a whole-tag fast path that falls back to the state machine for references, NULLs, duplicate attributes and other unusual markup.
- The tokenizer drives the tree builder in `html/treebuilder.py` (roadmap step 5b). It also keeps the historical handling of `<?` as a bogus comment, which is what browsers and the vendored html5lib tokenizer suite do; the live standard's newer processing-instruction states (13.2.5.72-76) are not implemented.
- `html/treebuilder.py` (roadmap step 6a) implements the WHATWG tree construction algorithm up to the insertion modes: `initial`, `before html`, `before head`, `in head`, `in head noscript`, `after head`, `in body`, `text`, `after body`, `in frameset`, `after frameset`, `after after body` and `after after frameset`, with the token cases in the standard's order. It has the spec's stack of open elements (no protected entries), the scope algorithms (default, list item, button, table), the head and form element pointers, the frameset-ok flag, "generate implied end tags" and "generate all implied end tags thoroughly", and the "reset the insertion mode appropriately" walk. Reprocessing a token loops in the dispatch instead of recursing. Text is buffered for the current run and written to one `Text` node when the run ends, so the `<p>a</x>a</x>...` pattern and long text runs stay linear; a run continues only while its node is at the same insertion location, so merging into an existing `Text` node never copies the growing string on every flush.
- `html/treebuilder.py` (roadmap step 6b) implements the list of active formatting elements (13.2.4.3). Each entry keeps the tag name and attributes of the token it was created from, markers are a unique sentinel object inserted by `applet`, `marquee`, `object`, `caption`, `td` and `th`, the Noah's Ark clause drops the earliest of four identical entries by comparing the stored token attributes without regard to order, and "reconstruct the active formatting elements" checks membership with an identity set of the open elements, so its common case is constant time. The Noah's Ark clause keeps a count per marker segment, keyed by tag name and attributes, so pushing an element with no identical entries does not scan the list. The adoption agency algorithm (13.2.6.4.7) follows the spec's numbered steps with the outer loop limit of 8 and the inner limit of 3, including the bookmark, and moves the furthest block's children with one list operation. The formatting start tags (`a`, `b`, `big`, `code`, `em`, `font`, `i`, `nobr`, `s`, `small`, `strike`, `strong`, `tt`, `u`) reconstruct and push onto the list, and their end tags run the adoption agency; `applet`, `marquee` and `object` insert a marker and their end tags clear the list up to it. All of the algorithm's searches run from the end of the stack and the list, where the elements it looks for usually are.
- `html/treebuilder.py` (roadmap step 6c) implements the table insertion modes: `in table`, `in table text`, `in caption`, `in column group`, `in table body`, `in row` and `in cell`, with the implicit `<tbody>` for a `tr`, `td` or `th` in "in table", the implicit `<colgroup>` for a `col`, the table scope checks, "clear the stack back to a table / table body / table row context", "close the cell", the pending table character tokens of "in table text", and the `caption`, `td` and `th` markers. "The appropriate place for inserting a node" (13.2.6.1) is implemented in full, with the foster-parenting flag and an override target, and elements, comments and characters all insert through it, so misnested content goes immediately before the last table (or into the element above it on the stack when the table has no parent). The adoption agency's last insertion also uses it, so it foster-parents. Pending text remembers its insertion location and is written to the `Text` node immediately before that location, or to a new one when there is none; the table lookup searches the parent's children from the end, because foster-parented content sits right before a table near the end of its parent.
- `html/treebuilder.py` (roadmap step 6d) implements templates. `TemplateElement` keeps its parsed children in `content`, a `DocumentFragment`, so the element's own `child_nodes` stay empty and `children`, `text_content` and the query methods do not look inside, as in browsers. The builder keeps the stack of template insertion modes (13.2.4.2), implements the "in template" insertion mode (13.2.6.4.16), and "the appropriate place for inserting a node" redirects every insertion whose target is a `template` element into its contents, so elements, comments and pending text all go there and foster parenting stays inside the contents. A template start tag pushes a marker and "in template", and an end tag pops back to the previous mode. The `html`, `body` and `form` steps of "in body", the `form` step of "in table" and the end-of-file handling (which the table modes defer to) check for a template element on the stack of open elements. That check is a constant-time count of open template elements (`_open_template_count`); the fragment context is not on the stack, so it is not consulted. While a template is open a form start tag does not set the form element pointer and a form end tag closes the open form instead of the pointer's element. Fragment parsing in a `template` context starts in "in template". Cloning a template copies its contents only for a deep clone, and serialization writes the contents' children between the template's tags. Whitespace after `</body>` and after `</html>` is now processed with the "in body" rules, so it reconstructs active formatting elements.
- `<select>` parsing follows the live standard, not the older "in select" and "in select in table" modes: `select`, `option`, `optgroup`, `hr`, `input`, `textarea` and `keygen` are handled by "in body" steps, which check the default scope for a `select` element (there is no separate select scope). A nested `select` start tag pops the open one and is ignored, `input` pops it, `hr` and `option`/`optgroup` generate implied end tags first, and formatting elements stay inside it.
- The DOCTYPE in the "initial" mode sets `Document.mode` (`"no-quirks"`, `"quirks"` or `"limited-quirks"`, default `"no-quirks"`) using the standard's public/system identifier table. Mode currently affects only `<table>` start tags in body, which close an open `<p>` unless the document is in quirks mode.
- Fragment parsing follows 13.4: a new document with a single root `html` element on the stack, the context element kept detached, the tokenizer state from the context element, "reset the insertion mode appropriately" from the context element, and the form element pointer from the nearest `form` ancestor of an element context. A `template` context pushes "in template" onto the stack of template insertion modes first, so it parses in "in template". The context document's mode is copied when it can be found by walking the context element's ancestors. The root element's children are moved into the returned `DocumentFragment`. The tokenizer's `last_start_tag` is deliberately left unset, so an end tag matching the context element stays text. When `context` is a tag name string, a detached HTML `Element` is created for it. Table contexts (`table`, `tbody`, `tr`, `td`, `caption`, `colgroup`, ...) now reset to their table modes, as the spec's walk requires. An SVG or MathML context element is the adjusted current node while only the root `html` element is on the stack, so its contents parse in foreign content; the tokenizer's CDATA flag and content state follow the context element.
- Insertion modes, quirks mode, encoding sniffing, the list of active formatting elements, the adoption agency, the table modes, foster parenting, templates, fragment parsing and foreign content are done, so trees for badly nested markup and documents with a non-`html` doctype are much closer to browsers.
- `html/treebuilder.py` (roadmap step 6e-2) implements the tree construction dispatcher (13.2.6) and the rules for parsing tokens in foreign content (13.2.6.5). The `svg` and `math` start tags in "in body" insert a foreign element in the SVG or MathML namespace, and every `local_name` check against the stack of open elements now also checks the namespace where the spec means an HTML element: the scope algorithms and the "special" category include the MathML and SVG entries, while table and select scope stay HTML only. The open `p` and `template` counts count HTML elements only, so an SVG `template` is an ordinary foreign element with no template contents. Element and attribute names are adjusted with the spec's tables (`foreignobject` to `foreignObject`, `viewbox` to `viewBox`, `definitionurl` to `definitionURL`), `xlink:*`, `xml:*` and `xmlns*` attributes get their namespace, and successive foreign elements inherit the adjusted current node's namespace. The breakout start tags, `font` with a presentation attribute and the `br`/`p` end tags pop back to the nearest HTML element or integration point and reprocess the token in the insertion mode. MathML text integration points, HTML integration points (including `annotation-xml` with an HTML `encoding`) and CDATA sections are handled; the tokenizer's `allow_cdata` flag follows the adjusted current node. `parse_fragment` accepts an SVG or MathML context element and parses its contents in foreign content; string contexts stay HTML.
- Spec vs vendored tests: the suite is pinned at html5lib-tests commit `9329e64`. The vendored tree-construction cases encode the **new** `<select>` parsing: `webkit02-37` keeps a `<div>` and a `<button>` inside a `<select>` and `webkit02-42` keeps a `<div>` around an `<option>`, which only the new algorithm produces (the older "in select" modes ignored anything except options, optgroups, `hr` and a few form controls); `tests7-17` (`<select><select>X`) pops the open select and leaves the `X` after it. The suite also encodes the live spec's insertion-mode numbering, which has no select modes: "text" is 13.2.6.4.8, "in table" through "in cell" are 13.2.6.4.9-15, "in template" 16, and "after body" through "after after frameset" 17-21. The earlier comments here and in `treebuilder.py` used the old numbering after "in template" (19-23) and were wrong. Step 6c follows the vendored cases' new select algorithm, including the live default scope (which contains `select`). The four `webkit02-44` to `-47` cases also expect the `selectedcontent` element to receive a clone of the selected option's contents, which is the `select` element's DOM update algorithm, not tree construction, so they stay expected failures. The live standard's parser sanitizer, declarative shadow roots and processing-instruction states are out of scope for this parser.
- Conformance baseline: the html5lib-tests tree-construction suite is vendored at commit `9329e64` under `tests/data/html5lib-tests/`. It collects 1,796 cases: 1,787 pass, 5 are expected failures (grouped by cause in `tests/dom/conformance/expected_failures.txt`; none of them raise an exception) and 4 need their scripts run, which `tests/dom/test_document_write.py` does. The remaining failures are all in the "Other" group: the four `selectedcontent` cases and the `plain-text-unsafe-0` carriage-return case. Step 6e cleared the foreign content group (281 cases, including the foreign fragment contexts the harness used to reject); step 6d cleared the templates group (109 cases); step 6c cleared the tables/foster parenting (94), implicit tbody (76) and adoption agency (4) groups.
- Tokenizer conformance: the vendored tokenizer suite (same commit) collects 7,032 cases after expanding `initialStates`. All of them pass, so `tests/dom/conformance/tokenizer_expected_failures.txt` is empty. The runner compares tokens (adjacent `Character` tokens coalesced) and parse-error codes in order, ignoring line and column. `xmlViolation.test` is excluded because it tests the XML coercion rules, which the tokenizer does not implement.
- Benchmark (`tools/bench_parse.py`, best of 5, development machine): `dom.parse` of the 1 MB synthetic page takes 0.90-0.99 s and of the 1 MB content page (many references, comments and inline scripts) 0.34-0.38 s. The synthetic page uses formatting elements inside paragraphs and a small table in every block, so it pays for reconstructing them and for the table modes; step 6e-2 is within benchmark noise of step 6e-1 (roughly 0-3% slower, depending on the run), because the dispatcher reads one stack flag per token and the stack helpers keep it up to date. It is still well inside the 1.4 s budget. `--chunks` times `dom.Parser` over bytes: step 8 leaves `dom.parse` where it was, 1 KB and 64 KB chunks cost the same as the whole text, and 1-byte chunks take about 5.5 s for either 1 MB page (one call and one token at a time). The 76 KB of concatenated tree-construction `#data` sections parse in 0.012-0.014 s. Absolute times depend on the machine; compare ratios. `tests/dom/test_parser.py` also has slow scaling tests (text split by stray end tags, text split by comments, 5,000 nested elements, unclosed formatting elements, repeated misnesting, a furthest block with many children, repeated `<a>`, text after closed formatting elements, text split inside reconstructed formatting elements, text merged into one node, rows and cells with and without implied end tags, foster-parented text and elements, whitespace-only table text, many tables, deeply nested `<a><div>`, many distinct formatting elements, many sibling templates, deeply nested templates, text split by tags inside a template, many sibling `<svg>` elements, deeply nested SVG elements, long text inside SVG and many foreign breakouts) that compare N with 4N and fail on superlinear growth.
- `nodes.py`: `Node`, `ParentNode`, `Document`, `DocumentFragment`, `DocumentType`, `Element`, `TemplateElement`, `CharacterData`, `Text`, `Comment`, using `__slots__`. `TemplateElement` has a `content` `DocumentFragment` for the template contents; it has no associated document, because this tree has no node document concept. There is exactly one Python object per node. `Document` has a `mode` attribute (`"no-quirks"`, `"quirks"` or `"limited-quirks"`, default `"no-quirks"`) set by the tree builder from the DOCTYPE. A `DocumentType` has `name`, `public_id` and `system_id` (empty strings when absent, as in the DOM Standard). Elements provide `query_selector`/`query_selector_all`/`matches` (via `css.selectors`; an element is its own scoping root, so `:scope` and a top-level `&` match it, while a `Document` or `DocumentFragment` query passes no scope and `:scope` means the tree root), `tag_name`, `namespace_uri`, `attributes` (read-only mapping), `get_attribute`/`set_attribute`/`has_attribute`/`remove_attribute`, `set_attribute_ns`/`get_attribute_ns`/`attribute_namespace_uri`, `id`, `class_list`, `children`, `child_nodes`, parent and sibling accessors (O(1) amortized through a per-node index hint into the parent's `child_nodes`, renumbered in one pass when stale) and `text_content`. Tree mutation is `append`, `insert_before`, `replace_child`, `replace_with`, `remove` and `clone(deep=False)`; a deep clone of a template also clones its contents, and cloning copies the element and attribute namespaces. `Document` adds `create_element` (which returns a `TemplateElement` for an HTML `template`), `create_element_ns`, `create_text_node`, `create_comment` and `create_document_fragment`. Inserting a `DocumentFragment` inserts its children in order and leaves it empty; validation happens before any mutation, so a failed insertion changes neither the tree nor the fragment. Invalid tree operations (cycles, a reference that is not a child, a second document element or doctype, a doctype after the document element, a doctype outside a document, text in a document) raise `HierarchyRequestError`, a `ValueError` subclass.
- Namespaces (roadmap step 6e-1, [ADR 0011](../adr/0011-element-namespaces.md)): `dom/namespaces.py` holds the six Infra URIs, exported from `fastenough.dom` (`HTML_NAMESPACE`, `SVG_NAMESPACE`, `MATHML_NAMESPACE`, `XLINK_NAMESPACE`, `XML_NAMESPACE`, `XMLNS_NAMESPACE`). `Element.namespace_uri` defaults to `HTML_NAMESPACE`. Only HTML-namespace elements lowercase their local name and their attribute names; foreign elements keep their case, so SVG elements can be named `foreignObject` or `clipPath`, and `tag_name` returns that local name unchanged. `Document.create_element_ns(namespace_uri, qualified_name)` creates a foreign element and rejects a prefixed qualified name with `ValueError`, because parsed elements have no prefix. `attributes` is keyed by qualified name. `set_attribute_ns`, `get_attribute_ns` and `attribute_namespace_uri` record attribute namespaces in a per-element dict that is only allocated when first used; `set_attribute` and `remove_attribute` keep that dict consistent. Step 6e-2 makes the tree builder use the namespaces now.
- `serialize.py`: the HTML fragment serialization algorithm. `Element.inner_html` and `Element.outer_html`, `DocumentFragment.inner_html` and `Document.outer_html` serialize through it. A `template` serializes the children of its template contents between its tags. The void-element, raw-text and template-contents rules apply only to HTML-namespace elements, so a foreign element named `br` or `script` is serialized normally. Tag names are written as stored, so foreign case is preserved, and an attribute is written with its qualified name (`xlink:href`, `xml:lang`, `xmlns:xlink`). Void elements get no end tag and their children are not serialized; text in raw text parents is written literally; everything else escapes `&`, U+00A0, `<` and `>` (and `"` in attribute values, which are always double-quoted). Comments and doctypes are serialized as `<!--data-->` and `<!DOCTYPE name>` (doctype ids are not part of the HTML serialization), attributes keep their stored order, and no leading newline is added for `pre`/`textarea`/`listing` (the current spec has no such step).
- `elements.py` holds the element categories shared by the parser, serializer and fragment parsing (`VOID_ELEMENTS`, `RAW_TEXT_ELEMENTS`, and the tokenizer-mode sets `RCDATA_ELEMENTS`, `RAWTEXT_ELEMENTS`, `SCRIPT_DATA_ELEMENTS`, `PLAINTEXT_ELEMENTS`).
- `attributes.py`: `ClassList`, a live set-like view of an element's `class` attribute, with `add`, `remove`, `toggle` and `replace`. Reads and writes always go through the attribute.
- The public API uses PEP 8 snake_case, and `DOMLoader` was removed in favor of `parse()`.
- Events (roadmap step 7, [ADR 0031](../adr/0031-events-and-mutation-observers.md)): `events.py` has `EventTarget` (every `Node` is one, and it can be used alone), `Event`, `CustomEvent`, `MouseEvent` and `fire_event`, with the dispatch algorithm of §2.9 (iterative, so tree depth is no limit), `capture`/`once`/`passive`/`signal`, the default passive value for touch and wheel events on the document, root and body, `composed_path()`, the legacy `return_value`, `cancel_bubble`, `init_event` and `Document.create_event`, and an activation behavior hook. Listener exceptions are reported, not raised. `abort.py` has `AbortController` and `AbortSignal` (`abort`, `any`, `throw_if_aborted`).
- Mutation observers (step 7): `MutationObserver` with `observe` (the `MutationObserverInit` members as keywords, with its `TypeError` cases), `disconnect` and `take_records`, `MutationRecord`, and transient registered observers. Records are queued by `append`, `insert_before`, `replace_child`, `replace_with`, `remove`, `DocumentFragment` insertion, `set_attribute`, `set_attribute_ns`, `remove_attribute`, `remove_attribute_ns`, `ClassList` writes, the `inner_html` and `text_content` setters, and `CharacterData` (`data`, `append_data`, `insert_data`, `delete_data`, `replace_data`) and `Text.split_text`. The parser queues nothing. A mutation costs one test while no observer exists; parsing is unchanged. `inner_html` and `text_content` use "replace all": one record, linear in the children. Delivery: `document.notify_mutation_observers()`, or a host hook (`set_mutation_microtask_hook`).
- `ClassList` follows the DOM's update steps: a change writes the attribute even when the value stays the same.
- Form controls ([ADR 0043](../adr/0043-page-driver-and-front-ends.md)): `button`, `input`, `option`, `select` and `textarea` are `ControlElement`s that hold live state (value and its dirty flag, checkedness, selectedness, the parser's form). `dom.forms` has the HTML Standard's rules over it: form owner, value sanitization, radio groups, selectedness, reset, implicit submission, constraint validation, the entry list and `submission()` (method, URL, body and content type for the three encodings). `dom.set_focused_element` and `dom.set_target_element` record what `:focus`, `:focus-visible`, `:focus-within` and `:target` match. Gaps: no `ValidityState` API, no `dirname`, and `badInput` is not tracked.
- Gaps of step 8: no `document.open`/`close` (a `write` that would need it raises `NotSupportedError`), SVG scripts and DOM-inserted scripts are not run, a host cannot mark style sheets as blocking scripts, the parser queues no mutation records, and preparing a script walks to the root (cost in tree depth).
- Gaps: no live ranges, `normalize()`, `replace_children`, `insert_adjacent_*`, `outerHTML` setter or `Attr` nodes; no `Window`, shadow trees or node document; no `AbortSignal.timeout()` or event handler attributes; no element implements activation behavior (`a`, checkbox and radio are `ui`'s to plug in); character data offsets count code points, not UTF-16 units; `split_text` queues its child list record before its character data record, as the standard says (Chrome 158 does the reverse).

## Roadmap

1. ~~Native node tree and pure Python parsing, dropping `lxml` and `cssselect`.~~ Done (node tree and an interim parser; the WHATWG tokenizer replaced `html.parser` in step 5b).
2. ~~Settle the public names and add the rest of the basic tree API: `insert_before`, `replace_with`, `clone`, `create_element`, a live `ClassList`.~~ Done (snake_case names, `DOMLoader` removed, `HierarchyRequestError` added).
3. ~~**Serialization and fragment parsing** (`outer_html`, `inner_html`).~~ Done (HTML fragment serialization algorithm, `DocumentFragment`, `parse_fragment`, `inner_html` setter).
4. ~~**Conformance harness.** Vendor html5lib-tests and run the tree-construction suite against the current parser with an expected-failures list, so the gap is measured before the parser is replaced.~~ Done (tree-construction suite vendored, baseline recorded in `tests/dom/conformance/expected_failures.txt`).
5. **WHATWG tokenizer.**
   - 5a. ~~**WHATWG tokenizer, tested against the tokenizer suite.**~~ Done (`dom/html/tokenizer.py`, `dom/html/entities.py`; all 7,032 suite cases pass).
   - 5b. ~~**Switch the tree builder from `html.parser` to the new tokenizer.** Wire `dom/html/tokenizer.py` into the tree builder, including the state switches for RCDATA, RAWTEXT, script data and PLAINTEXT, `last_start_tag` and the foreign-content CDATA flag.~~ Done (`html/treebuilder.py` iterates over tokenizer tokens, sets the content modes and fragment initial state, records doctype ids, and handles the NULL and `<pre>`/`<listing>`/`<textarea>` newline rules).
   - 5c. ~~**Make the tokenizer linear time on long runs.**~~ Done (run fast paths for comments, attribute values, tag and attribute names, DOCTYPE names and identifiers, CDATA and the script data escaped states; text, comment, attribute, tag and DOCTYPE buffers are assembled once per token; the named character reference lookup reads a bounded slice instead of the rest of the input).
6. **Full tree builder.**
   - 6a. ~~**Insertion modes.** New `dom/html/treebuilder.py` with insertion-mode dispatch and a spec stack of open elements; the modes initial, before html, before head, in head, in head noscript, after head, in body, text, after body, after after body, in frameset, after frameset, after after frameset; quirks mode from the DOCTYPE; "reset the insertion mode appropriately"; the spec's fragment parsing setup.~~ Done (the modes above, `Document.mode`, the spec fragment setup, pending text for linear time; tables, select, templates, formatting elements and foreign content are shimmed).
   - 6b. ~~**Active formatting elements and the adoption agency algorithm.** Markers, Noah's Ark clause, "reconstruct the active formatting elements", adoption agency.~~ Done (`treebuilder.py` has the list with markers and the Noah's Ark clause, a linear-time reconstruct, the adoption agency with the outer and inner loop limits, and the in-body steps that use them; 82 more conformance cases pass, and the four adoption cases left need table modes).
   - 6c. ~~**Table modes.** In table, in table text, in caption, in column group, in table body, in row, in cell; foster parenting, implicit `<tbody>`/`<colgroup>`, and `<select>` parsing (the live standard has no separate select modes).~~ Done (`treebuilder.py` has the seven table modes with the implicit `<tbody>`/`<colgroup>`, "the appropriate place for inserting a node" with foster parenting, location-aware pending text, the live standard's select handling, and end-first searches in the adoption agency and the Noah's Ark clause; 188 more conformance cases pass and the tables, implicit tbody and adoption groups are empty).
   - 6d. ~~**Templates.** Template contents, stack of template insertion modes, in template mode.~~ Done (`TemplateElement` with a `content` `DocumentFragment`, the stack of template insertion modes, the "in template" mode, insertion redirected into template contents, the template checks in the other modes and in fragment parsing, template-aware cloning and serialization; 109 more conformance cases pass and the templates group is empty. Whitespace after the body now goes through the in-body rules, as the spec requires).
   - 6e. ~~**Foreign content (SVG/MathML).** Needs element namespaces first, which is a design change (ADR).~~ Done (`dom/namespaces.py`, `Element.namespace_uri` and the `*_ns` attribute methods in step 6e-1, then the tree construction dispatcher, the foreign content rules, attribute and tag name adjustment, integration points, CDATA and foreign fragment contexts in step 6e-2; 281 more conformance cases pass and the foreign content group is empty).
     - 6e-1. ~~**Element and attribute namespaces** in the node model, the CSS selector engine and the serializer, recorded in an ADR.~~ Done ([ADR 0011](../adr/0011-element-namespaces.md): `dom/namespaces.py`, `Element.namespace_uri`, `Document.create_element_ns`, the `*_ns` attribute methods, the optional `namespace_uri` in the CSS element protocol with case-sensitive matching for foreign elements, namespace-aware serialization and conformance dump. The parser still created only HTML elements until 6e-2).
     - 6e-2. ~~**Tree builder foreign content rules:** the `svg` and `math` start tags and the "in foreign content" mode, attribute and tag name adjustment, CDATA sections, and foreign fragment contexts.~~ Done (`treebuilder.py` has the dispatcher, the foreign content rules, the adjustment tables, namespace-aware stack checks and integration points; the conformance dump accepts foreign fragment contexts; 281 more conformance cases pass, including the foreign fragment group).
7. ~~**Events and mutation observers.**~~ Done (DOM §2, §3 and §4.3, [ADR 0031](../adr/0031-events-and-mutation-observers.md); see "Current state").
8. ~~**Incremental parsing and script hooks** for the page driver, including `document.write`.~~ Done ([ADR 0033](../adr/0033-incremental-parsing-and-script-hooks.md); `html/parser.py` and `html/scripting.py`).

## Testing

General conventions are in [../testing.md](../testing.md).

- Unit tests under `tests/dom/` as today.
- Conformance: the [html5lib-tests](https://github.com/html5lib/html5lib-tests) tokenizer and tree-construction suites, vendored as data files under `tests/data/` with their license, run as parametrized pytest cases. Known failures are tracked as an explicit expected-failure list, so progress is measurable. Both runners live in `tests/dom/conformance/` (`test_tree_construction.py` and `test_tokenizer.py`); run them with `pytest -m conformance`. After an intentional tree-builder change regenerate its list with `.venv/bin/python tools/update_html5lib_expected_failures.py` and review the diff. The tokenizer list (`tokenizer_expected_failures.txt`) is maintained by hand and is currently empty.
- A small benchmark, `tools/bench_parse.py`, measures `dom.parse` (and, with `--tokenizer`, the tokenizer alone) on a deterministic 1 MB synthetic page, a deterministic 1 MB content-heavy page (references, comments and inline scripts), and the concatenated tree-construction `#data` inputs, best of 5. It is a script, not part of the test run.

## Open questions

- **Memory layout.** The node classes use `__slots__`. Measure on large documents before considering a more compact array-based representation.
- **Sibling lookup cost.** Sibling accessors read a per-node `_index` hint into `parent.child_nodes` and renumber that parent's children in one pass when the hint is stale (code edits `child_nodes` directly, the tree builder among it), so access is O(1) amortized and a full scan after one insertion stays linear. A broken tree (a node claiming a parent it is not in) still raises `ValueError` through the `list.index` fallback.
- **Thread safety.** Document that a document is not thread-safe and must be used from one thread at a time, like browser DOMs.
- **Namespaces.** Element and attribute namespaces are modelled (ADR 0011); what remains open is how much foreign content the first foreign-content tree builder supports (CDATA, integration points, SVG/MathML attribute adjustment).
