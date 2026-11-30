"""HTML parsing into a ``Document``.

Tokenizing is done by the standard library's ``html.parser``, which decodes character
references and treats ``<script>``/``<style>`` content as raw text. Tree building is a
simplified version of the WHATWG tree construction algorithm: it always produces
``html``/``head``/``body``, puts head-only elements in ``<head>``, handles void
elements, and applies the common implied end tags (``<p>``, ``<li>``, ``<dd>``/``<dt>``,
headings, table rows and cells, ``<option>``). It does not implement the adoption
agency algorithm, foster parenting, implicit ``<tbody>`` or foreign content (SVG,
MathML), so trees for badly nested markup can differ from those built by browsers.
"""

from html.parser import HTMLParser

from .elements import VOID_ELEMENTS
from .nodes import Comment, Document, DocumentFragment, DocumentType, Element, Text

# Elements that belong in <head> when they appear before <body> starts.
HEAD_ELEMENTS = frozenset(
    {
        "base",
        "basefont",
        "bgsound",
        "link",
        "meta",
        "noscript",
        "script",
        "style",
        "template",
        "title",
    }
)

HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

_WHITESPACE = " \t\n\r\f"

# Fragment contexts whose content is text. ``noscript`` is left out because
# scripting is disabled, so it is parsed as markup.
RCDATA_CONTEXTS = frozenset({"textarea", "title"})
RAWTEXT_CONTEXTS = frozenset(
    {"iframe", "noembed", "noframes", "plaintext", "script", "style", "xmp"}
)

# Start tags that close an open <p> element.
CLOSES_P = HEADINGS | frozenset(
    {
        "address", "article", "aside", "blockquote", "center", "dd", "details", "dialog",
        "dir", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form",
        "header", "hgroup", "hr", "li", "listing", "main", "menu", "nav", "ol", "p",
        "plaintext", "pre", "search", "section", "summary", "table", "ul", "xmp",
    }
)  # fmt: skip

# Scope boundaries, see "has an element in scope" in the HTML spec.
DEFAULT_SCOPE = frozenset(
    {"applet", "caption", "html", "table", "td", "th", "marquee", "object", "template"}
)
BUTTON_SCOPE = DEFAULT_SCOPE | {"button"}
LIST_ITEM_SCOPE = DEFAULT_SCOPE | {"ol", "ul"}
TABLE_SCOPE = frozenset({"html", "table", "template"})

# An end tag that does not match the current node is ignored when one of these
# elements sits between the current node and the matching element.
SPECIAL = (
    DEFAULT_SCOPE
    | CLOSES_P
    | VOID_ELEMENTS
    | frozenset(
        {
            "body", "button", "colgroup", "frame", "frameset", "head", "iframe",
            "noembed", "noframes", "noscript", "object", "script", "select", "style",
            "tbody", "textarea", "tfoot", "thead", "title", "tr",
        }
    )
)  # fmt: skip


def parse(html):
    """Parse an HTML string into a ``Document``.

    Every call uses a new parser, so this is safe to call from several threads.
    """
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder.document


def parse_fragment(html, context="body"):
    """Parse ``html`` as a fragment in ``context`` and return a ``DocumentFragment``.

    ``context`` is a tag name or an element; only its element type matters. For
    raw text and RCDATA contexts (``script``, ``style``, ``title``, ``textarea``,
    ...) the markup is kept as text.

    This is an approximation of the spec's fragment parsing algorithm: the
    interim tree builder below is reused with a container standing in for the
    context element. The context element's attributes, form owner and namespace
    are not modelled, ``noscript`` is parsed as markup because scripting is
    disabled, an end tag that matches the context element ends raw text mode
    instead of staying text, and the tree builder's usual limitations (no
    adoption agency, foster parenting or implicit ``tbody``) apply.
    """
    name = _context_name(context)
    builder = _TreeBuilder(fragment_context=name)
    builder.feed(html)
    builder.close()
    fragment = DocumentFragment()
    for child in list(builder.container.child_nodes):
        fragment.append(child)
    return fragment


def _context_name(context):
    if isinstance(context, Element):
        return context.local_name
    if not isinstance(context, str):
        raise TypeError("context must be an element or a tag name")
    name = context.lower()
    if not name or any(char in _WHITESPACE for char in name):
        raise ValueError(f"invalid context name {context!r}")
    return name


class _TreeBuilder(HTMLParser):
    def __init__(self, fragment_context=None):
        super().__init__(convert_charrefs=True)
        self.document = Document()
        self.html = None
        self.head = None
        self.body = None
        self.container = None
        # Open elements, innermost last. Before <body>: [html] or [html, head, ...].
        self.stack = []
        if fragment_context is not None:
            self._set_up_fragment(fragment_context)

    def _set_up_fragment(self, context):
        """Create the implicit structure and a container standing in for ``context``."""
        self.html = self.document.append(Element("html"))
        self.head = self.html.append(Element("head"))
        self.body = self.html.append(Element("body"))
        self.container = self.body.append(Element(context))
        # pop_until and close_any_other never pop the first two entries, so the
        # context container is protected like <body> is in a whole document.
        self.stack = [self.html, self.container]
        if context in RCDATA_CONTEXTS:
            self.set_cdata_mode(context, escapable=True)
        elif context in RAWTEXT_CONTEXTS:
            self.set_cdata_mode(context, escapable=False)

    @property
    def current(self):
        return self.stack[-1] if self.stack else self.document

    # Implicit structure

    def ensure_html(self):
        if self.html is None:
            self.html = self.document.append(Element("html"))
            self.stack = [self.html]

    def ensure_head(self, attrs=()):
        self.ensure_html()
        if self.head is None:
            self.head = self.html.append(Element("head", _attributes(attrs)))
            self.stack = [self.html, self.head]

    def ensure_body(self, attrs=()):
        self.ensure_head()
        if self.body is None:
            self.body = self.html.append(Element("body", _attributes(attrs)))
            self.stack = [self.html, self.body]

    # html.parser callbacks

    def handle_decl(self, decl):
        if (
            decl[:7].lower() == "doctype"
            and self.html is None
            and self.document.doctype is None
        ):
            parts = decl[7:].split()
            self.document.append(DocumentType(parts[0].lower() if parts else ""))

    def handle_comment(self, data):
        self.current.append(Comment(data))

    def handle_startendtag(self, tag, attrs):
        # HTML ignores the self-closing flag; void elements are closed anyway.
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        if tag == "html":
            self.ensure_html()
            _merge_attributes(self.html, attrs)
            return

        if self.body is None:
            if tag == "head":
                self.ensure_head(attrs)
                return
            if tag == "body":
                self.ensure_body(attrs)
                return
            if tag in HEAD_ELEMENTS:
                self.ensure_head()
                if self.current is self.html:  # after </head>: reopen it
                    self.stack.append(self.head)
                self.insert(tag, attrs)
                return
            self.ensure_body()
        elif tag == "body":
            _merge_attributes(self.body, attrs)
            return
        elif tag == "head":
            return

        self.close_implied_by(tag)
        self.insert(tag, attrs)

    def handle_endtag(self, tag):
        if self.body is None:
            if tag == "head":
                # "before head" creates the head element and reprocesses the
                # token, so </head> at the start produces an empty <head>.
                self.ensure_head()
                self.stack = [self.html]
            elif tag in ("body", "html", "br"):
                # These are reprocessed through "anything else" until they
                # reach the body. </br> then acts like the <br> start tag.
                self.ensure_body()
                if tag == "br":
                    self.insert("br", ())
            elif (
                self.html is not None
                and self.current.local_name == tag
                and tag not in ("html", "head")
            ):
                self.stack.pop()
            # Any other end tag before <body> exists is ignored, as the
            # "initial", "before html" and "before head" modes require.
            return

        if tag in ("body", "html"):
            return
        if tag == "p":
            if not self.in_scope({"p"}, BUTTON_SCOPE):
                self.insert("p", ())
            self.pop_until({"p"})
        elif tag == "li":
            if self.in_scope({"li"}, LIST_ITEM_SCOPE):
                self.pop_until({"li"})
        elif tag in ("dd", "dt"):
            if self.in_scope({tag}, DEFAULT_SCOPE):
                self.pop_until({tag})
        elif tag in HEADINGS:
            if self.in_scope(HEADINGS, DEFAULT_SCOPE):
                self.pop_until(HEADINGS)
        else:
            self.close_any_other(tag)

    def handle_data(self, data):
        # Outside <body> (and not inside e.g. <title>), whitespace is dropped and
        # other text implicitly starts the body.
        if self.body is None and self.current in (self.document, self.html, self.head):
            data = data.lstrip(" \t\n\r\f")
            if not data:
                return
            self.ensure_body()
        last = self.current.child_nodes[-1] if self.current.child_nodes else None
        if isinstance(last, Text):
            last.data += data
        else:
            self.current.append(Text(data))

    def close(self):
        super().close()
        self.ensure_body()

    # Tree construction helpers

    def insert(self, tag, attrs):
        element = self.current.append(Element(tag, _attributes(attrs)))
        if tag not in VOID_ELEMENTS:
            self.stack.append(element)

    def in_scope(self, names, boundaries):
        for element in reversed(self.stack):
            if element.local_name in names:
                return True
            if element.local_name in boundaries:
                return False
        return False

    def pop_until(self, names):
        """Pop open elements up to and including the innermost one named in ``names``."""
        while len(self.stack) > 2:  # never pop <body> or <html>
            if self.stack.pop().local_name in names:
                return

    def close_implied_by(self, tag):
        """Close the open elements that a new ``tag`` start tag implicitly ends."""
        if tag == "li" and self.in_scope({"li"}, LIST_ITEM_SCOPE):
            self.pop_until({"li"})
        elif tag in ("dd", "dt") and self.in_scope({"dd", "dt"}, DEFAULT_SCOPE):
            self.pop_until({"dd", "dt"})
        elif tag in ("td", "th") and self.in_scope({"td", "th"}, TABLE_SCOPE):
            self.pop_until({"td", "th"})
        elif tag == "tr" and self.in_scope({"tr"}, TABLE_SCOPE):
            self.pop_until({"tr"})
        elif tag in ("thead", "tbody", "tfoot") and self.in_scope(
            {"thead", "tbody", "tfoot"}, TABLE_SCOPE
        ):
            self.pop_until({"thead", "tbody", "tfoot"})
        elif tag in ("option", "optgroup") and self.current.local_name == "option":
            self.stack.pop()
        if tag == "optgroup" and self.current.local_name == "optgroup":
            self.stack.pop()

        if tag in CLOSES_P and self.in_scope({"p"}, BUTTON_SCOPE):
            self.pop_until({"p"})
        if tag in HEADINGS and self.current.local_name in HEADINGS:
            self.stack.pop()

    def close_any_other(self, tag):
        """The spec's "any other end tag" steps: close ``tag`` unless a special element is in the way."""
        for index in range(len(self.stack) - 1, 1, -1):
            name = self.stack[index].local_name
            if name == tag:
                del self.stack[index:]
                return
            if name in SPECIAL:
                return


def _attributes(attrs):
    """Convert html.parser attributes to a dict. The first duplicate wins, as in browsers."""
    result = {}
    for name, value in attrs:
        result.setdefault(name, "" if value is None else value)
    return result


def _merge_attributes(element, attrs):
    for name, value in _attributes(attrs).items():
        if not element.has_attribute(name):
            element.set_attribute(name, value)
