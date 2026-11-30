"""HTML parsing into a ``Document``.

Tokenizing is done by our WHATWG tokenizer in ``html/tokenizer.py``. Tree building
is a simplified version of the WHATWG tree construction algorithm: it always
produces ``html``/``head``/``body``, puts head-only elements in ``<head>``, handles
void elements, switches the tokenizer into RCDATA, RAWTEXT, script data and
PLAINTEXT for elements whose content is text, and applies the common implied end
tags (``<p>``, ``<li>``, ``<dd>``/``<dt>``, headings, table rows and cells,
``<option>``). It ignores U+0000 characters in body text and drops the newline
right after ``<pre>``, ``<listing>`` and ``<textarea>``, as the spec requires. It
does not implement insertion modes, the adoption agency algorithm, foster
parenting, implicit ``<tbody>`` or foreign content (SVG, MathML), so trees for
badly nested markup can differ from those built by browsers.
"""

from .elements import (
    PLAINTEXT_ELEMENTS,
    RAWTEXT_ELEMENTS,
    RCDATA_ELEMENTS,
    SCRIPT_DATA_ELEMENTS,
    VOID_ELEMENTS,
)
from .html.tokenizer import (
    Character,
    Comment,
    Doctype,
    EndTag,
    StartTag,
    State,
    Tokenizer,
)
from .nodes import (
    Comment as CommentNode,
)
from .nodes import (
    Document,
    DocumentFragment,
    DocumentType,
    Element,
    Text,
)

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
    builder.parse(html)
    return builder.document


def parse_fragment(html, context="body"):
    """Parse ``html`` as a fragment in ``context`` and return a ``DocumentFragment``.

    ``context`` is a tag name or an element; only its element type matters. For
    RCDATA and text contexts (``script``, ``style``, ``title``, ``textarea``,
    ...) the markup is kept as text.

    This is an approximation of the spec's fragment parsing algorithm: the
    interim tree builder below is reused with a container standing in for the
    context element. The context element's attributes, form owner and namespace
    are not modelled, ``noscript`` is parsed as markup because scripting is
    disabled, and the tree builder's usual limitations (no adoption agency,
    foster parenting or implicit ``tbody``) apply.
    """
    name = _context_name(context)
    builder = _TreeBuilder(fragment_context=name)
    builder.parse(html)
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


def _fragment_state(context):
    """The tokenizer's initial state when parsing a fragment in ``context``."""
    if context in RCDATA_ELEMENTS:
        return State.RCDATA
    if context in RAWTEXT_ELEMENTS:
        return State.RAWTEXT
    if context in SCRIPT_DATA_ELEMENTS:
        return State.SCRIPT_DATA
    if context in PLAINTEXT_ELEMENTS:
        return State.PLAINTEXT
    return State.DATA


class _TreeBuilder:
    def __init__(self, fragment_context=None):
        self.document = Document()
        self.html = None
        self.head = None
        self.body = None
        self.container = None
        self.fragment_context = fragment_context
        # Open elements, innermost last. Before <body>: [html] or [html, head, ...].
        self.stack = []
        self.tokenizer = None
        # Set after <pre>, <listing> and <textarea>: an immediately following LF
        # is dropped ("in body" insertion mode).
        self.drop_next_lf = False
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

    def parse(self, html):
        tokenizer = Tokenizer(html)
        self.tokenizer = tokenizer
        if self.fragment_context is not None:
            # "Parsing HTML fragments": start in the context element's content
            # mode. last_start_tag is deliberately left unset, so an end tag
            # matching the context stays text.
            tokenizer.state = _fragment_state(self.fragment_context)
        for token in tokenizer:
            self.dispatch(token)
        self.ensure_body()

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
            self.head = self.html.append(Element("head", attrs))
            self.stack = [self.html, self.head]

    def ensure_body(self, attrs=()):
        self.ensure_head()
        if self.body is None:
            self.body = self.html.append(Element("body", attrs))
            self.stack = [self.html, self.body]

    # Token dispatch

    def dispatch(self, token):
        token_type = type(token)
        if token_type is Character:
            data = token.data
            if self.drop_next_lf:
                self.drop_next_lf = False
                data = data.removeprefix("\n")
            self.handle_data(data)
            return

        self.drop_next_lf = False
        if token_type is StartTag:
            self.handle_start_tag(token.name, token.attributes)
        elif token_type is EndTag:
            self.handle_end_tag(token.name)
        elif token_type is Comment:
            self.handle_comment(token.data)
        elif token_type is Doctype:
            self.handle_doctype(token)

    def handle_doctype(self, token):
        if self.html is None and self.document.doctype is None:
            self.document.append(
                DocumentType(
                    token.name or "",
                    token.public_id or "",
                    token.system_id or "",
                )
            )

    def handle_comment(self, data):
        self.current.append(CommentNode(data))

    def handle_start_tag(self, tag, attrs):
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

    def handle_end_tag(self, tag):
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
        if "\x00" in data:
            # "in body" ignores U+0000 characters. Reprocessing one still moves
            # the parser into the body, which matters when the body does not
            # exist yet.
            data = data.replace("\x00", "")
            if self.body is None:
                self.ensure_body()
        elif self.body is None and self.current in (
            self.document,
            self.html,
            self.head,
        ):
            # Outside <body> (and not inside e.g. <title>), whitespace is dropped
            # and other text implicitly starts the body.
            data = data.lstrip(_WHITESPACE)
            if not data:
                return
            self.ensure_body()
        if not data:
            return
        last = self.current.child_nodes[-1] if self.current.child_nodes else None
        if isinstance(last, Text):
            last.data += data
        else:
            self.current.append(Text(data))

    # Tree construction helpers

    def insert(self, tag, attrs=()):
        element = self.current.append(Element(tag, attrs))
        if tag not in VOID_ELEMENTS:
            self.stack.append(element)
        self._enter_text_mode(tag)
        if tag in ("pre", "listing", "textarea"):
            self.drop_next_lf = True
        return element

    def _enter_text_mode(self, tag):
        """Put the tokenizer into the content mode of the element just inserted."""
        tokenizer = self.tokenizer
        if tokenizer is None:
            return
        if tag in RCDATA_ELEMENTS:
            state = State.RCDATA
        elif tag in RAWTEXT_ELEMENTS:
            state = State.RAWTEXT
        elif tag in SCRIPT_DATA_ELEMENTS:
            state = State.SCRIPT_DATA
        elif tag in PLAINTEXT_ELEMENTS:
            state = State.PLAINTEXT
        else:
            return
        tokenizer.state = state
        tokenizer.last_start_tag = tag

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


def _merge_attributes(element, attrs):
    """Merge token attributes into ``element``, keeping the first value for a name."""
    for name, value in attrs.items():
        if not element.has_attribute(name):
            element.set_attribute(name, value)
