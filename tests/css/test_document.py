"""Tests for fastenough.css.document (document_stylesheets) and sheet-level gating."""

import time

import pytest

from fastenough import css, dom


class FakeElement:
    """Minimal element implementing the css.document / css.selectors protocol."""

    def __init__(
        self,
        local_name,
        attrs=None,
        children=(),
        *,
        namespace_uri=dom.HTML_NAMESPACE,
        child_text_content=None,
        text_content="",
    ):
        self.local_name = local_name
        self._attrs = dict(attrs or {})
        self._children = list(children)
        if namespace_uri is not None:
            self.namespace_uri = namespace_uri
        if child_text_content is not None:
            self.child_text_content = child_text_content
        self.text_content = text_content
        self.parent_element = None
        self.previous_element_sibling = None
        self.next_element_sibling = None
        for index, child in enumerate(self._children):
            child.parent_element = self
            if index > 0:
                child.previous_element_sibling = self._children[index - 1]
                self._children[index - 1].next_element_sibling = child

    def get_attribute(self, name):
        return self._attrs.get(name)

    def element_children(self):
        return iter(self._children)


class FakeDocument:
    """Minimal document root implementing the ADR 0015 protocol."""

    def __init__(self, children, *, character_set=None):
        self._children = list(children)
        if character_set is not None:
            self.character_set = character_set

    def element_children(self):
        return iter(self._children)


def _el(tag, attrs=None, children=(), **kwargs):
    return FakeElement(tag, attrs, children, **kwargs)


def _dom_from_spec(spec_builder):
    """Build a real DOM Document from a small declarative spec."""
    html, loader = spec_builder("dom")
    return dom.parse(html), loader


def _fake_from_spec(spec_builder):
    """Build a FakeDocument from the same declarative spec."""
    root, loader = spec_builder("fake")
    return root, loader


def _make_html_or_fake(
    mode,
    *,
    head_nodes,
    body_nodes=(),
    character_set="UTF-8",
):
    if mode == "dom":
        parts = ["<!doctype html><html><head>"]
        for kind, attrs, text in head_nodes:
            parts.append(_serialize_spec_node(kind, attrs, text))
        parts.append("</head><body>")
        for kind, attrs, text in body_nodes:
            parts.append(_serialize_spec_node(kind, attrs, text))
        parts.append("</body></html>")
        doc = dom.parse("".join(parts))
        doc.character_set = character_set
        return doc
    head = _el("head", children=[_fake_spec_node(n) for n in head_nodes])
    body = _el("body", children=[_fake_spec_node(n) for n in body_nodes])
    return FakeDocument(
        [_el("html", children=[head, body])], character_set=character_set
    )


def _serialize_spec_node(kind, attrs, text):
    attr_str = "".join(
        f' {k}="{v}"' if v is not None else "" for k, v in (attrs or {}).items()
    )
    if kind in ("base", "meta", "link"):
        return f"<{kind}{attr_str}>"
    if kind == "svg-style":
        return f"<svg><style{attr_str}>{text}</style></svg>"
    if kind == "template":
        inner = "".join(_serialize_spec_node(k, a, t) for k, a, t in text)
        return f"<template{attr_str}>{inner}</template>"
    if kind == "noscript":
        inner = "".join(_serialize_spec_node(k, a, t) for k, a, t in text)
        return f"<noscript{attr_str}>{inner}</noscript>"
    return f"<{kind}{attr_str}>{text}</{kind}>"


def _fake_spec_node(spec):
    kind, attrs, text = spec
    if kind == "svg-style":
        style = _el(
            "style",
            attrs,
            namespace_uri=dom.SVG_NAMESPACE,
            child_text_content=text,
            text_content=text,
        )
        return _el("svg", children=[style], namespace_uri=dom.SVG_NAMESPACE)
    if kind == "template":
        # Template contents are not exposed via element_children().
        return _el("template", attrs)
    if kind == "noscript":
        return _el("noscript", attrs, children=[_fake_spec_node(c) for c in text])
    if kind == "style":
        return _el("style", attrs, child_text_content=text, text_content=text)
    return _el(kind, attrs)


@pytest.mark.parametrize("backend", ["dom", "fake"])
def test_interleaved_style_and_link_tree_order_and_resolver_sheet_order(backend):
    doc = _make_html_or_fake(
        backend,
        head_nodes=[
            ("style", {}, "p { color: red; }"),
            ("link", {"rel": "stylesheet", "href": "a.css"}, ""),
            ("svg-style", {}, "p { color: green; }"),
        ],
        body_nodes=[
            ("link", {"rel": "stylesheet", "href": "b.css"}, ""),
            ("p", {}, "hi"),
        ],
    )
    files = {
        "https://example.com/a.css": "p { color: blue; }",
        "https://example.com/b.css": "p { color: purple; }",
    }
    sheets = css.document_stylesheets(
        doc, url="https://example.com/page.html", loader=files.get
    )

    assert len(sheets) == 4
    assert [s.href for s in sheets] == [
        None,
        "https://example.com/a.css",
        None,
        "https://example.com/b.css",
    ]
    assert [s.url for s in sheets] == [
        "https://example.com/page.html",
        "https://example.com/a.css",
        "https://example.com/page.html",
        "https://example.com/b.css",
    ]
    assert all(not s.disabled for s in sheets)

    resolver = css.StyleResolver(user_agent=(), author=sheets)
    p = next(iter(css.selectors.compile("p").select(doc)))
    assert [m.sheet_order for m in resolver.matched_rules(p)] == [0, 1, 2, 3]
    assert resolver.computed_style(p)["color"] == css.values.Color(128, 0, 128, 1.0)


@pytest.mark.parametrize("backend", ["dom", "fake"])
@pytest.mark.parametrize(
    ("base_hrefs", "doc_url", "expected_base", "expected_link"),
    [
        (
            [],
            "https://example.com/dir/page.html",
            "https://example.com/dir/page.html",
            "https://example.com/dir/s.css",
        ),
        (
            ["https://cdn.example/assets/"],
            "https://example.com/page.html",
            "https://cdn.example/assets/",
            "https://cdn.example/assets/s.css",
        ),
        (
            ["https://first.example/", "https://second.example/"],
            "https://example.com/page.html",
            "https://first.example/",
            "https://first.example/s.css",
        ),
        (
            ["sub/"],
            "https://example.com/dir/page.html",
            "https://example.com/dir/sub/",
            "https://example.com/dir/sub/s.css",
        ),
        (
            ["data:text/plain,ignored"],
            "https://example.com/page.html",
            "https://example.com/page.html",
            "https://example.com/s.css",
        ),
        (
            ["javascript:void(0)"],
            "https://example.com/page.html",
            "https://example.com/page.html",
            "https://example.com/s.css",
        ),
        ([], None, None, "s.css"),
    ],
)
def test_base_href_resolution(
    backend, base_hrefs, doc_url, expected_base, expected_link
):
    head_nodes = [("base", {"href": href}, "") for href in base_hrefs]
    head_nodes.append(("style", {}, "@import 's.css';"))
    head_nodes.append(("link", {"rel": "stylesheet", "href": "s.css"}, ""))
    doc = _make_html_or_fake(backend, head_nodes=head_nodes)
    seen = []

    def loader(target):
        seen.append(target)
        return "p { color: red; }"

    sheets = css.document_stylesheets(doc, url=doc_url, loader=loader)
    assert len(sheets) == 2
    assert sheets[0].url == expected_base
    assert sheets[0].rules[0].url == expected_link
    assert sheets[1].href == expected_link
    assert seen == [expected_link]


@pytest.mark.parametrize("backend", ["dom", "fake"])
@pytest.mark.parametrize(
    ("kind", "type_attr", "expected_count"),
    [
        ("style", None, 1),
        ("style", "", 1),
        ("style", "text/css", 1),
        ("style", "TEXT/CSS", 1),
        ("style", "text/plain", 0),
        ("style", "text/css; charset=utf-8", 0),
        ("svg-style", None, 1),
        ("svg-style", "", 1),
        ("svg-style", "text/css", 1),
        ("svg-style", "text/plain", 0),
        ("link", None, 1),
        ("link", "", 1),
        ("link", "text/css", 1),
        ("link", "TEXT/CSS", 1),
        ("link", "text/css; charset=utf-8", 1),
        ("link", "text/plain", 0),
    ],
)
def test_type_attribute_filtering(backend, kind, type_attr, expected_count):
    attrs = {} if type_attr is None else {"type": type_attr}
    if kind == "link":
        attrs.update({"rel": "stylesheet", "href": "a.css"})
    doc = _make_html_or_fake(backend, head_nodes=[(kind, attrs, "p { color: red; }")])
    sheets = css.document_stylesheets(
        doc,
        url="https://example.com/",
        loader=lambda _u: "p { color: red; }",
    )
    assert len(sheets) == expected_count


@pytest.mark.parametrize("backend", ["dom", "fake"])
@pytest.mark.parametrize(
    ("rel", "href", "expected_count"),
    [
        ("stylesheet", "a.css", 1),
        ("STYLESHEET", "a.css", 1),
        ("icon\t\n\f\r stylesheet", "a.css", 1),
        ("icon\u00a0stylesheet", "a.css", 0),
        ("alternate", "a.css", 0),
        ("stylesheet", "", 0),
        ("stylesheet", None, 0),
    ],
)
def test_rel_tokens_and_empty_href(backend, rel, href, expected_count):
    attrs = {"rel": rel}
    if href is not None:
        attrs["href"] = href
    doc = _make_html_or_fake(backend, head_nodes=[("link", attrs, "")])
    sheets = css.document_stylesheets(
        doc, url="https://example.com/", loader=lambda _u: "p { color: red; }"
    )
    assert len(sheets) == expected_count


@pytest.mark.parametrize("backend", ["dom", "fake"])
def test_style_sheet_sets_and_disabled_rules(backend):
    doc = _make_html_or_fake(
        backend,
        head_nodes=[
            # Persistent (empty title -> None)
            ("link", {"rel": "stylesheet", "href": "base.css", "title": ""}, ""),
            # Reversed order: alternate before preferred of the same name
            (
                "link",
                {
                    "rel": "alternate stylesheet",
                    "href": "alt-first.css",
                    "title": "Theme",
                },
                "",
            ),
            # Preferred (first non-alternate with non-empty title)
            ("style", {"title": "Theme"}, "p { color: green; }"),
            # Another alternate set
            (
                "link",
                {"rel": "alternate stylesheet", "href": "dark.css", "title": "Dark"},
                "",
            ),
            # Untitled alternate -> disabled
            ("link", {"rel": "alternate stylesheet", "href": "untitled.css"}, ""),
            # Empty title alternate -> disabled
            (
                "link",
                {"rel": "alternate stylesheet", "href": "empty-title.css", "title": ""},
                "",
            ),
            # Case-sensitive title mismatch -> disabled
            ("link", {"rel": "stylesheet", "href": "case.css", "title": "theme"}, ""),
            # style[disabled] content attribute is ignored (IDL only)
            ("style", {"disabled": ""}, "p { margin-top: 4px; }"),
        ],
    )
    fetched = []

    def loader(u):
        fetched.append(u)
        return "p { color: blue; }"

    sheets = css.document_stylesheets(doc, url="https://example.com/", loader=loader)
    assert [s.title for s in sheets] == [
        None,
        "Theme",
        "Theme",
        "Dark",
        None,
        None,
        "theme",
        None,
    ]
    assert [s.disabled for s in sheets] == [
        False,
        False,
        False,
        True,
        True,
        True,
        True,
        False,
    ]
    assert [s.alternate for s in sheets] == [
        False,
        True,
        False,
        True,
        True,
        True,
        False,
        False,
    ]

    # style_set selects another set; empty string disables all sets (keeps persistent).
    dark_sheets = css.document_stylesheets(
        doc, url="https://example.com/", loader=loader, style_set="Dark"
    )
    assert [s.disabled for s in dark_sheets] == [
        False,
        True,
        True,
        False,
        True,
        True,
        True,
        False,
    ]

    persistent_only = css.document_stylesheets(
        doc, url="https://example.com/", loader=loader, style_set=""
    )
    assert [s.disabled for s in persistent_only] == [
        False,
        True,
        True,
        True,
        True,
        True,
        True,
        False,
    ]


@pytest.mark.parametrize("backend", ["dom", "fake"])
def test_link_disabled_attribute_is_not_fetched(backend):
    doc = _make_html_or_fake(
        backend,
        head_nodes=[
            ("link", {"rel": "stylesheet", "href": "skip.css", "disabled": ""}, ""),
            ("link", {"rel": "stylesheet", "href": "keep.css"}, ""),
        ],
    )
    fetched = []

    def loader(u):
        fetched.append(u)
        return "p { color: red; }"

    sheets = css.document_stylesheets(doc, url="https://example.com/", loader=loader)
    assert fetched == ["https://example.com/keep.css"]
    assert len(sheets) == 1
    assert sheets[0].href == "https://example.com/keep.css"


@pytest.mark.parametrize("backend", ["dom", "fake"])
def test_meta_default_style_pragma(backend):
    doc = _make_html_or_fake(
        backend,
        head_nodes=[
            ("link", {"rel": "stylesheet", "href": "a.css", "title": "First"}, ""),
            (
                "link",
                {"rel": "alternate stylesheet", "href": "b.css", "title": "Second"},
                "",
            ),
            ("meta", {"http-equiv": "default-style", "content": ""}, ""),
            ("meta", {"http-equiv": "Default-Style", "content": "Second"}, ""),
            (
                "link",
                {"rel": "alternate stylesheet", "href": "c.css", "title": "Third"},
                "",
            ),
            ("meta", {"http-equiv": "default-style", "content": "Third"}, ""),
        ],
    )
    sheets = css.document_stylesheets(
        doc, url="https://example.com/", loader=lambda _u: "p { color: red; }"
    )
    assert [s.disabled for s in sheets] == [True, True, False]


@pytest.mark.parametrize("backend", ["dom", "fake"])
def test_failing_links_are_visible_and_do_not_hijack_preferred_set(backend):
    doc = _make_html_or_fake(
        backend,
        head_nodes=[
            ("link", {"rel": "stylesheet", "href": "boom.css", "title": "Broken"}, ""),
            ("link", {"rel": "stylesheet", "href": "missing.css"}, ""),
            ("link", {"rel": "stylesheet", "href": "badtype.css"}, ""),
            ("link", {"rel": "stylesheet", "href": "ok.css", "title": "Good"}, ""),
        ],
    )

    def loader(u):
        if u.endswith("boom.css"):
            raise OSError("network down")
        if u.endswith("missing.css"):
            return None
        if u.endswith("badtype.css"):
            return 12345
        return "p { color: green; }"

    sheets = css.document_stylesheets(doc, url="https://example.com/", loader=loader)
    assert len(sheets) == 4
    assert isinstance(sheets[0].load_error, OSError)
    assert isinstance(sheets[1].load_error, LookupError)
    assert isinstance(sheets[2].load_error, TypeError)
    assert sheets[3].load_error is None
    assert [s.disabled for s in sheets] == [True, True, True, False]
    assert sheets[0].href == "https://example.com/boom.css"
    assert sheets[0].owner_node is not None

    no_loader_sheets = css.document_stylesheets(doc, url="https://example.com/")
    assert all(isinstance(s.load_error, RuntimeError) for s in no_loader_sheets)
    assert all(s.disabled for s in no_loader_sheets)


@pytest.mark.parametrize("backend", ["dom", "fake"])
def test_template_excluded_and_noscript_included(backend):
    doc = _make_html_or_fake(
        backend,
        head_nodes=[
            ("template", {}, [("style", {}, "p { color: red; }")]),
            ("noscript", {}, [("style", {}, "p { color: green; }")]),
        ],
    )
    sheets = css.document_stylesheets(doc)
    assert len(sheets) == 1
    assert sheets[0].rules[0].longhands[0].name == "color"
    assert sheets[0].rules[0].longhands[0].value == css.values.Color(0, 128, 0, 1.0)


def test_child_text_content_vs_text_content():
    # Mutated HTML <style>
    doc = dom.parse("<style>p { color: red; }</style>")
    style = doc.query_selector("style")
    span = doc.create_element("span")
    span.append(doc.create_text_node("/* bogus */"))
    style.append(span)
    sheets = css.document_stylesheets(doc)
    assert len(sheets) == 1
    assert len(sheets[0].rules) == 1

    # SVG <style> with <desc> child
    svg_doc = dom.parse(
        "<svg><style><desc>not css</desc>rect { fill: red; }</style></svg>"
    )
    svg_sheets = css.document_stylesheets(svg_doc)
    assert len(svg_sheets) == 1
    assert len(svg_sheets[0].rules) == 1
    assert svg_sheets[0].rules[0].selector_text == "rect"

    # Fake element without child_text_content falls back to text_content
    fallback_el = FakeElement("style", text_content="p { color: blue; }")
    fake_doc = FakeDocument([FakeElement("html", children=[fallback_el])])
    assert len(css.document_stylesheets(fake_doc)[0].rules) == 1

    # Fake element with child_text_content="" does NOT fall back to text_content
    empty_child_text_el = FakeElement(
        "style", child_text_content="", text_content="p { color: blue; }"
    )
    fake_doc2 = FakeDocument([FakeElement("html", children=[empty_child_text_el])])
    assert css.document_stylesheets(fake_doc2)[0].rules == []


def test_environment_encoding_from_parse_bytes_and_link_charset():
    # windows-1252 byte 0x80 is U+20AC (€); UTF-8 would decode it as U+FFFD.
    html = b'<!doctype html><link rel="stylesheet" href="a.css"><link rel="stylesheet" href="b.css" charset="utf-8">'
    doc = dom.parse_bytes(html, transport_encoding="windows-1252")
    assert doc.character_set == "windows-1252"

    euro_css = b'.a { content: "\x80"; }'
    sheets = css.document_stylesheets(
        doc,
        url="https://example.com/",
        loader=lambda _u: euro_css,
    )
    assert sheets[0].rules[0].longhands[0].value == ("€",)
    assert sheets[1].rules[0].longhands[0].value == ("\ufffd",)


def test_resolver_honours_disabled_and_media_on_root_sheets():
    doc = dom.parse(
        "<style>@layer a; @keyframes k { from { opacity: 0; } } p { color: red; }</style>"
        '<style media="print">@layer b; @keyframes kp { from { opacity: 0; } } p { color: blue; }</style>'
        "<p>hi</p>"
    )
    sheets = css.document_stylesheets(doc)
    p = doc.query_selector("p")

    screen_resolver = css.StyleResolver(user_agent=(), author=sheets)
    assert screen_resolver.computed_style(p)["color"] == css.values.Color(
        255, 0, 0, 1.0
    )
    assert screen_resolver.layer_order(css.Origin.AUTHOR) == (("a",),)
    assert screen_resolver.keyframes("k") is not None
    assert screen_resolver.keyframes("kp") is None

    print_resolver = css.StyleResolver(
        user_agent=(), author=sheets, media=css.media.MediaContext(media_type="print")
    )
    assert print_resolver.computed_style(p)["color"] == css.values.Color(0, 0, 255, 1.0)
    assert print_resolver.layer_order(css.Origin.AUTHOR) == (("a",), ("b",))
    assert print_resolver.keyframes("kp") is not None

    # Toggling sheet.disabled takes effect in a new resolver.
    sheets[0].disabled = True
    toggled_resolver = css.StyleResolver(user_agent=(), author=sheets)
    assert toggled_resolver.layer_order(css.Origin.AUTHOR) == ()
    assert toggled_resolver.keyframes("k") is None
    assert toggled_resolver.matched_rules(p) == []


@pytest.mark.slow
def test_adversarial_10000_style_elements():
    styles = "".join("<style>p { color: red; }</style>" for _ in range(10_000))
    doc = dom.parse(f"<!doctype html><head>{styles}</head><p>hi</p>")
    sheets = css.document_stylesheets(doc)
    assert len(sheets) == 10_000


def test_adversarial_10000_links_to_one_url_shared_budget():
    links = "".join('<link rel="stylesheet" href="same.css">' for _ in range(10_000))
    doc = dom.parse(f"<!doctype html><head>{links}</head>")
    calls = 0

    def loader(_u):
        nonlocal calls
        calls += 1
        return "p { color: red; }"

    sheets = css.document_stylesheets(doc, url="https://example.com/", loader=loader)
    assert calls == 1
    assert len(sheets) == 10_000
    parsed_count = sum(1 for s in sheets if s.load_error is None)
    failed_count = sum(1 for s in sheets if s.load_error is not None)
    assert parsed_count == css.MAX_IMPORTS
    assert failed_count == 10_000 - css.MAX_IMPORTS


def test_adversarial_link_repeat_allowance_shared_budget():
    # A 300,000-char sheet (> IMPORT_REPEAT_ALLOWANCE of 262,144):
    # link 1 is free (distinct_chars=300,000), link 2 repeats 300,000 <= 300,000 + 262,144,
    # link 3 would repeat 600,000 > 562,144 and fails with load_error.
    big_css = "/* " + ("a" * 299_990) + " */ p{}"
    assert len(big_css) > css.IMPORT_REPEAT_ALLOWANCE
    doc = dom.parse(
        "<!doctype html><head>"
        '<link rel="stylesheet" href="big.css">'
        '<link rel="stylesheet" href="big.css">'
        '<link rel="stylesheet" href="big.css">'
        "</head>"
    )
    calls = 0

    def loader(_u):
        nonlocal calls
        calls += 1
        return big_css

    sheets = css.document_stylesheets(doc, url="https://example.com/", loader=loader)
    assert calls == 1
    assert len(sheets) == 3
    assert sheets[0].load_error is None
    assert not sheets[0].disabled
    assert sheets[1].load_error is None
    assert not sheets[1].disabled
    assert isinstance(sheets[2].load_error, RuntimeError)
    assert sheets[2].disabled is True


def test_adversarial_cyclic_link_imports():
    doc = dom.parse(
        '<link rel="stylesheet" href="a.css"><link rel="stylesheet" href="b.css">'
    )
    files = {
        "https://example.com/a.css": "@import 'b.css'; p { color: red; }",
        "https://example.com/b.css": "@import 'a.css'; p { color: blue; }",
    }
    sheets = css.document_stylesheets(doc, url="https://example.com/", loader=files.get)
    assert len(sheets) == 2
    assert sheets[0].rules[0].stylesheet is not None
    assert sheets[0].rules[0].stylesheet.rules[0].stylesheet is None


def test_adversarial_10000_deep_tree():
    cur = FakeElement(
        "style",
        child_text_content="p { color: red; }",
        text_content="p { color: red; }",
    )
    for _ in range(10_000):
        cur = FakeElement("div", children=[cur])
    doc = FakeDocument([cur])
    sheets = css.document_stylesheets(doc)
    assert len(sheets) == 1


@pytest.mark.slow
def test_adversarial_1mb_page_linear_time():
    chunk = "<div><span>text</span></div>" * 35_000  # ~1 MB
    doc = dom.parse(f"<!doctype html><style>p {{ color: red; }}</style>{chunk}")
    start = time.perf_counter()
    sheets = css.document_stylesheets(doc)
    elapsed = time.perf_counter() - start
    assert len(sheets) == 1
    assert elapsed < 2.0


def test_end_to_end_parse_bytes_with_loader_media_and_alternate():
    page = (
        b"<!doctype html>"
        b"<head>"
        b'<base href="https://example.com/app/">'
        b"<style>body { color: #111111; } #print-only { color: #111111; }</style>"
        b'<link rel="stylesheet" href="css/main.css">'
        b'<link rel="stylesheet" href="css/print.css" media="print">'
        b'<link rel="alternate stylesheet" href="css/dark.css" title="Dark">'
        b"</head>"
        b'<body><p id="main">hi</p><p id="print-only">p</p></body>'
    )
    files = {
        "https://example.com/app/css/main.css": "@import 'sub.css'; #main { color: #222222; }",
        "https://example.com/app/css/sub.css": "#main { margin-top: 12px; }",
        "https://example.com/app/css/print.css": "#print-only { color: #333333; }",
        "https://example.com/app/css/dark.css": "#main { color: #eeeeee; }",
    }
    doc = dom.parse_bytes(page)
    main_p = doc.query_selector("#main")
    print_p = doc.query_selector("#print-only")

    sheets = css.document_stylesheets(
        doc, url="https://example.com/index.html", loader=files.get
    )
    screen_resolver = css.StyleResolver(author=sheets)
    assert screen_resolver.computed_style(main_p)["color"] == css.values.Color(
        34, 34, 34, 1.0
    )
    assert screen_resolver.computed_style(main_p)["margin-top"] == 12.0
    assert screen_resolver.computed_style(print_p)["color"] == css.values.Color(
        17, 17, 17, 1.0
    )

    print_resolver = css.StyleResolver(
        author=sheets, media=css.media.MediaContext(media_type="print")
    )
    assert print_resolver.computed_style(print_p)["color"] == css.values.Color(
        51, 51, 51, 1.0
    )

    dark_sheets = css.document_stylesheets(
        doc,
        url="https://example.com/index.html",
        loader=files.get,
        style_set="Dark",
    )
    dark_resolver = css.StyleResolver(author=dark_sheets)
    assert dark_resolver.computed_style(main_p)["color"] == css.values.Color(
        238, 238, 238, 1.0
    )
