"""The WHATWG HTML tree construction stage.

This module implements the HTML standard's tree builder (section 13.2.6)
stacked on top of the pure Python tokenizer in :mod:`fastenough.dom.html.tokenizer`.
It is written the way the standard is written: one method per insertion mode,
with the token cases in the same order as the specification.

Scripting is disabled, so the "scripting flag is disabled" branches apply:
``<noscript>`` is parsed as ordinary markup and the "in head noscript" insertion
mode is used.

The list of active formatting elements, its markers and Noah's Ark clause,
"reconstruct the active formatting elements" and the adoption agency algorithm
are implemented (roadmap step 6b), as are the table insertion modes and foster
parenting (roadmap step 6c), and template contents with the "in template" mode
(roadmap step 6d).

Step 6e of the parser roadmap is not implemented yet, and the places where its
behaviour is emulated are marked ``Interim until step 6e``: ``svg`` and ``math``
are ordinary HTML elements and the tokenizer's CDATA flag is left off.

The document mode (``no-quirks``, ``quirks`` or ``limited-quirks``) is read from
the DOCTYPE and stored on the ``Document``. It only changes table and paragraph
handling so far.
"""

import re

from ..elements import (
    PLAINTEXT_ELEMENTS,
    RAWTEXT_ELEMENTS,
    RCDATA_ELEMENTS,
    SCRIPT_DATA_ELEMENTS,
)
from ..nodes import (
    Comment,
    Document,
    DocumentFragment,
    DocumentType,
    Element,
    TemplateElement,
    Text,
    _create_element,
)
from .tokenizer import (
    Character,
    Doctype,
    EndTag,
    StartTag,
    State,
    Tokenizer,
)
from .tokenizer import (
    Comment as CommentToken,
)

_WHITESPACE = "\t\n\f\r "
_WHITESPACE_RE = re.compile(r"[\t\n\f\r ]*")

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

# The "special" category (13.2.4.2). Elements in this set stop the "any other
# end tag" walk and several "close the previous list item" loops.
_SPECIAL = frozenset(
    {
        "address", "applet", "area", "article", "aside", "base", "basefont",
        "bgsound", "blockquote", "body", "br", "button", "caption", "center",
        "col", "colgroup", "dd", "details", "dir", "div", "dl", "dt", "embed",
        "fieldset", "figcaption", "figure", "footer", "form", "frame",
        "frameset", "h1", "h2", "h3", "h4", "h5", "h6", "head", "header",
        "hgroup", "hr", "html", "iframe", "img", "input", "keygen", "li",
        "link", "listing", "main", "marquee", "menu", "meta", "nav",
        "noembed", "noframes", "noscript", "object", "ol", "p", "param",
        "plaintext", "pre", "script", "search", "section", "select", "source",
        "style", "summary", "table", "tbody", "td", "template", "textarea",
        "tfoot", "th", "thead", "title", "tr", "track", "ul", "wbr", "xmp",
        # The MathML and SVG name entries (mi, mo, mn, ms, mtext,
        # annotation-xml, foreignObject, desc) only apply to elements in those
        # namespaces and come back in step 6e, with namespace checks.
    }
)  # fmt: skip

# The "has an element in scope" boundaries (13.2.4.2).
_DEFAULT_SCOPE = frozenset(
    {
        "applet", "caption", "html", "table", "td", "th", "marquee", "object",
        "select", "template",
        # The MathML and SVG name entries (mi, mo, mn, ms, mtext,
        # annotation-xml, foreignObject, desc, title) only apply to elements in
        # those namespaces and come back in step 6e, with namespace checks.
    }
)  # fmt: skip
_LIST_ITEM_SCOPE = _DEFAULT_SCOPE | frozenset({"ol", "ul"})
_BUTTON_SCOPE = _DEFAULT_SCOPE | frozenset({"button"})
_TABLE_SCOPE = frozenset({"html", "table", "template"})

_IMPLIED_END_TAGS = frozenset(
    {"dd", "dt", "li", "optgroup", "option", "p", "rb", "rp", "rt", "rtc"}
)
_ALL_IMPLIED_END_TAGS = _IMPLIED_END_TAGS | frozenset(
    {"caption", "colgroup", "tbody", "td", "tfoot", "th", "thead", "tr"}
)

# Start tags that close an open <p> and then insert an element.
_BLOCK_START_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "center", "details",
        "dialog", "dir", "div", "dl", "fieldset", "figcaption", "figure",
        "footer", "header", "hgroup", "main", "menu", "nav", "ol", "p",
        "search", "section", "summary", "ul",
    }
)  # fmt: skip

# End tags handled by the "block end tag" rule.
_BLOCK_END_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "button", "center",
        "details", "dialog", "dir", "div", "dl", "fieldset", "figcaption",
        "figure", "footer", "header", "hgroup", "listing", "main", "menu",
        "nav", "ol", "pre", "search", "section", "select", "summary", "ul",
    }
)  # fmt: skip

# Elements in the formatting category (13.2.4.3) and the start tag group of the
# "in body" mode that pushes them onto the list of active formatting elements.
_FORMATTING_ELEMENTS = frozenset(
    {"a", "b", "big", "code", "em", "font", "i", "nobr", "s", "small",
     "strike", "strong", "tt", "u"}
)  # fmt: skip
_FORMATTING_START_ELEMENTS = _FORMATTING_ELEMENTS - frozenset({"a", "nobr"})
# Start tags that insert a marker at the end of the list of active formatting
# elements.
_FORMATTING_MARKER_ELEMENTS = frozenset({"applet", "marquee", "object"})
# Start tags the "in body" mode ignores: their content belongs to the table
# modes, or to frames and heads that cannot appear here.
_IGNORED_BODY_START_TAGS = frozenset(
    {
        "caption", "col", "colgroup", "frame", "head", "tbody", "td", "tfoot",
        "th", "thead", "tr",
    }
)  # fmt: skip
_TABLE_SECTIONS = frozenset({"tbody", "tfoot", "thead"})
# Start tags that close an open caption before being reprocessed in "in table".
_CAPTION_CLOSERS = frozenset(
    {"caption", "col", "colgroup", "tbody", "td", "tfoot", "th", "thead", "tr"}
)
# Start tags that close the current table body / row before being reprocessed
# in "in table" (13.2.6.4.13-14).
_TABLE_BODY_CLOSERS = frozenset({"caption", "col", "colgroup"}) | _TABLE_SECTIONS
_ROW_CLOSERS = frozenset({"caption", "col", "colgroup", "tr"}) | _TABLE_SECTIONS
# The element types "clear the stack back to a table / table body / table row
# context" stops at (13.2.6.4.9-14). A template element is a boundary there.
_TABLE_CONTEXT = frozenset({"html", "table", "template"})
_TABLE_BODY_CONTEXT = _TABLE_SECTIONS | frozenset({"html", "template"})
_TABLE_ROW_CONTEXT = frozenset({"html", "template", "tr"})
# Current nodes whose character content "in table" collects as pending table
# character tokens, and the elements foster parenting redirects insertions out
# of ("the appropriate place for inserting a node").
_TABLE_TEXT_CURRENT_NODES = frozenset(
    {"table", "tbody", "template", "tfoot", "thead", "tr"}
)
_TABLE_FOSTER_TARGETS = frozenset({"table", "tbody", "tfoot", "thead", "tr"})
_HEAD_ELEMENTS = frozenset(
    {"base", "basefont", "bgsound", "link", "meta", "noframes", "script",
     "style", "template", "title"}
)  # fmt: skip

# DOCTYPE values that put the document into quirks mode ("initial" insertion
# mode). Compared ASCII case-insensitively.
_QUIRKS_PUBLIC_IDS = frozenset(
    {
        "-//w3o//dtd w3 html strict 3.0//en//",
        "-/w3c/dtd html 4.0 transitional/en",
        "html",
    }
)  # fmt: skip
_QUIRKS_SYSTEM_ID = "http://www.ibm.com/data/dtd/v11/ibmxhtml1-transitional.dtd"
_QUIRKS_PUBLIC_PREFIXES = (
    "+//silmaril//dtd html pro v0r11 19970101//",
    "-//as//dtd html 3.0 aswedit + extensions//",
    "-//advasoft ltd//dtd html 3.0 aswedit + extensions//",
    "-//ietf//dtd html 2.0 level 1//",
    "-//ietf//dtd html 2.0 level 2//",
    "-//ietf//dtd html 2.0 strict level 1//",
    "-//ietf//dtd html 2.0 strict level 2//",
    "-//ietf//dtd html 2.0 strict//",
    "-//ietf//dtd html 2.0//",
    "-//ietf//dtd html 2.1e//",
    "-//ietf//dtd html 3.0//",
    "-//ietf//dtd html 3.2 final//",
    "-//ietf//dtd html 3.2//",
    "-//ietf//dtd html 3//",
    "-//ietf//dtd html level 0//",
    "-//ietf//dtd html level 1//",
    "-//ietf//dtd html level 2//",
    "-//ietf//dtd html level 3//",
    "-//ietf//dtd html strict level 0//",
    "-//ietf//dtd html strict level 1//",
    "-//ietf//dtd html strict level 2//",
    "-//ietf//dtd html strict level 3//",
    "-//ietf//dtd html strict//",
    "-//ietf//dtd html//",
    "-//metrius//dtd metrius presentational//",
    "-//microsoft//dtd internet explorer 2.0 html strict//",
    "-//microsoft//dtd internet explorer 2.0 html//",
    "-//microsoft//dtd internet explorer 2.0 tables//",
    "-//microsoft//dtd internet explorer 3.0 html strict//",
    "-//microsoft//dtd internet explorer 3.0 html//",
    "-//microsoft//dtd internet explorer 3.0 tables//",
    "-//netscape comm. corp.//dtd html//",
    "-//netscape comm. corp.//dtd strict html//",
    "-//o'reilly and associates//dtd html 2.0//",
    "-//o'reilly and associates//dtd html extended 1.0//",
    "-//o'reilly and associates//dtd html extended relaxed 1.0//",
    "-//sq//dtd html 2.0 hotmetal + extensions//",
    "-//softquad software//dtd hotmetal pro 6.0::19990601::extensions to html 4.0//",
    "-//softquad//dtd hotmetal pro 4.0::19971010::extensions to html 4.0//",
    "-//spyglass//dtd html 2.0 extended//",
    "-//sun microsystems corp.//dtd hotjava html//",
    "-//sun microsystems corp.//dtd hotjava strict html//",
    "-//w3c//dtd html 3 1995-03-24//",
    "-//w3c//dtd html 3.2 draft//",
    "-//w3c//dtd html 3.2 final//",
    "-//w3c//dtd html 3.2//",
    "-//w3c//dtd html 3.2s draft//",
    "-//w3c//dtd html 4.0 frameset//",
    "-//w3c//dtd html 4.0 transitional//",
    "-//w3c//dtd html experimental 19960712//",
    "-//w3c//dtd html experimental 970421//",
    "-//w3c//dtd w3 html//",
    "-//w3o//dtd w3 html 3.0//",
    "-//webtechs//dtd mozilla html 2.0//",
    "-//webtechs//dtd mozilla html//",
)
_QUIRKS_FRAMESET_PREFIX = "-//w3c//dtd html 4.01 frameset//"
_QUIRKS_TRANSITIONAL_PREFIX = "-//w3c//dtd html 4.01 transitional//"
_LIMITED_QUIRKS_PUBLIC_PREFIXES = (
    "-//w3c//dtd xhtml 1.0 frameset//",
    "-//w3c//dtd xhtml 1.0 transitional//",
)


class _EOFMarker:
    __slots__ = ()


_EOF = _EOFMarker()

# A marker in the list of active formatting elements (13.2.4.3). A unique
# object, so it cannot collide with an entry (``None`` would be ambiguous).
_MARKER = object()


class _FormattingEntry:
    """One element entry in the list of active formatting elements.

    The entry keeps the tag name and attributes of the token the element was
    created from, so the element can be created again when it is reconstructed
    or cloned by the adoption agency algorithm.
    """

    __slots__ = ("attributes", "element", "name")

    def __init__(self, element, name, attributes):
        self.element = element
        self.name = name
        self.attributes = attributes

    def replaced_by(self, element):
        return _FormattingEntry(element, self.name, self.attributes)


def parse(html):
    """Parse an HTML string into a ``Document``.

    Every call uses a new builder, so this is safe to call from several threads.
    """
    builder = _TreeBuilder()
    builder.run(Tokenizer(html))
    return builder.document


def parse_fragment(html, context="body"):
    """Parse ``html`` as a fragment in ``context`` and return a ``DocumentFragment``.

    ``context`` is a tag name or an element. The spec's "Parsing HTML fragments"
    algorithm (13.4) is used: a new document with a single root ``html`` element
    is created, the context element is not inserted into the tree, the insertion
    mode is reset from the context element, and the root element's children are
    moved into the returned fragment. For RCDATA and text contexts (``script``,
    ``style``, ``title``, ``textarea``, ...) the markup is kept as text.

    The tokenizer's ``last_start_tag`` is deliberately left unset, as the spec's
    fragment setup does not make the context element the "last start tag" token:
    an end tag matching the context element therefore stays text.
    """
    context_element = _context_element(context)
    builder = _TreeBuilder(fragment_context=context_element)
    tokenizer = Tokenizer(html)
    tokenizer.state = _fragment_state(context_element.local_name)
    builder.run(tokenizer)
    return builder.move_children_into_fragment()


def _context_element(context):
    """Return the context element, creating a detached one for a tag name."""
    if isinstance(context, Element):
        return context
    if not isinstance(context, str):
        raise TypeError("context must be an element or a tag name")
    name = context.lower()
    if not name or any(char in _WHITESPACE for char in name):
        raise ValueError(f"invalid context name {context!r}")
    return _create_element(name)


def _fragment_state(name):
    """The tokenizer's initial state when parsing a fragment in ``name``."""
    if name in RCDATA_ELEMENTS:
        return State.RCDATA
    if name in RAWTEXT_ELEMENTS:
        return State.RAWTEXT
    if name in SCRIPT_DATA_ELEMENTS:
        return State.SCRIPT_DATA
    if name in PLAINTEXT_ELEMENTS:
        return State.PLAINTEXT
    return State.DATA


def _owner_document(node):
    """The Document at the end of ``node``'s ancestor chain, if any."""
    while node is not None and not isinstance(node, Document):
        node = node.parent
    return node


def _split_whitespace(data):
    """Split ``data`` into its leading ASCII whitespace and the rest."""
    end = _WHITESPACE_RE.match(data).end()
    return data[:end], data[end:]


def _is_whitespace(data):
    return _WHITESPACE_RE.match(data).end() == len(data)


def _whitespace_characters(data):
    """The ASCII whitespace characters in ``data``, in order."""
    if _is_whitespace(data):
        return data
    return "".join(char for char in data if char in _WHITESPACE)


def _merge_attributes(element, attributes):
    """Add token attributes the element does not have yet, keeping its values."""
    for name, value in attributes.items():
        if not element.has_attribute(name):
            element.set_attribute(name, value)


def _formatting_key(entry):
    """The tag name and attributes of a formatting entry, as a hashable key."""
    return (entry.name, frozenset(entry.attributes.items()))


def _doctype_mode(token):
    """The document mode a DOCTYPE token selects ("initial" insertion mode)."""
    name = (token.name or "").lower()
    public_id = (token.public_id or "").lower()
    system_id = (token.system_id or "").lower()
    system_missing = not token.system_id

    if token.force_quirks or name != "html":
        return "quirks"
    if public_id in _QUIRKS_PUBLIC_IDS or system_id == _QUIRKS_SYSTEM_ID:
        return "quirks"
    if public_id.startswith(_QUIRKS_PUBLIC_PREFIXES):
        return "quirks"
    if system_missing and public_id.startswith(
        (_QUIRKS_FRAMESET_PREFIX, _QUIRKS_TRANSITIONAL_PREFIX)
    ):
        return "quirks"
    if public_id.startswith(_LIMITED_QUIRKS_PUBLIC_PREFIXES):
        return "limited-quirks"
    if not system_missing and public_id.startswith(
        (_QUIRKS_FRAMESET_PREFIX, _QUIRKS_TRANSITIONAL_PREFIX)
    ):
        return "limited-quirks"
    return "no-quirks"


class _TreeBuilder:
    """One run of the tree construction stage. Create a new one per parse."""

    def __init__(self, fragment_context=None):
        self.document = Document()
        self.stack = []
        # Identity set of the elements on the stack, so "reconstruct the
        # active formatting elements" can tell whether an entry is still open
        # without scanning the stack. It holds references, not ids, so a
        # freed element cannot leave a stale id behind.
        self._open_element_set = set()
        self.active_formatting = []
        # Counts of the active formatting entries after the last marker, keyed
        # by tag name and attributes. They keep the Noah's Ark clause constant
        # time when the new element has no identical entries on the list.
        self._formatting_counts = [{}]
        self.insertion_mode = self._initial
        self.original_insertion_mode = self._initial
        self.head_element_pointer = None
        self.form_element_pointer = None
        self.frameset_ok = True
        # The stack of template insertion modes (13.2.4.2). It has one entry per
        # open template element, plus one for a template fragment context.
        self.template_insertion_modes = []
        # Number of template elements on the stack, for the constant-time
        # "there is a template element on the stack" checks.
        self._open_template_count = 0
        self.fragment_context_element = fragment_context
        self.tokenizer = None
        self.stopped = False
        self._open_p_count = 0
        self._drop_next_lf = False
        # Foster parenting ("anything else" in "in table") redirects insertions
        # out of the table into its parent.
        self.foster_parenting = False
        # "In table text" collects character tokens until the next non-character
        # token.
        self._pending_table_text = None
        # Text is buffered in ``_open_text_pieces`` and written to
        # ``_open_text`` once, when the run ends. See ``_insert_character``.
        # The location is remembered so pending text can survive while it is
        # still immediately before the insertion point.
        self._open_text = None
        self._open_text_pieces = None
        self._open_text_parent = None
        self._open_text_reference = None
        if fragment_context is not None:
            self._set_up_fragment(fragment_context)

    # Fragment parsing (13.4)

    def _set_up_fragment(self, context):
        source = _owner_document(context)
        if source is not None:
            self.document.mode = source.mode
        root = _create_element("html")
        self._append_node(self.document, root)
        self.stack = [root]
        self._open_element_set = {root}
        if context.local_name == "template":
            # A fragment in a template context starts in "in template" mode.
            self.template_insertion_modes.append(self._in_template)
        # "Reset the insertion mode appropriately" uses the context element when
        # the walk reaches the root of the stack (the fragment case).
        self.insertion_mode = self._reset_insertion_mode()
        self.form_element_pointer = self._fragment_form_pointer(context)

    def _fragment_form_pointer(self, context):
        node = context
        while node is not None:
            if isinstance(node, Element) and node.local_name == "form":
                return node
            node = node.parent
        return None

    def _fragment_context_is(self, name):
        """Whether the fragment context element has the tag name ``name``."""
        context = self.fragment_context_element
        return context is not None and context.local_name == name

    def move_children_into_fragment(self):
        """Move the root element's children into a new DocumentFragment."""
        self._commit_text()
        root = self.stack[0]
        fragment = DocumentFragment()
        children = root.child_nodes
        fragment.child_nodes[:] = children
        for child in children:
            child.parent = fragment
        children.clear()
        return fragment

    # Driver

    def run(self, tokenizer):
        self.tokenizer = tokenizer
        for token in tokenizer:
            self._dispatch(token)
        self._dispatch(_EOF)
        self._commit_text()

    def _dispatch(self, token):
        if type(token) is Character:
            if self._drop_next_lf:
                self._drop_next_lf = False
                data = token.data
                if data.startswith("\n"):
                    data = data[1:]
                    if not data:
                        return
                    token = Character(data)
        else:
            self._drop_next_lf = False
        while not self.stopped:
            if not self.insertion_mode(token):
                return

    def _process_using(self, mode, token):
        """Process ``token`` using another mode's rules.

        A mode that returns ``True`` has switched ``insertion_mode`` to where
        the token must be reprocessed, so the reprocessing continues with that
        mode, exactly as the dispatch loop does.
        """
        while True:
            if not mode(token):
                return
            if self.stopped:
                return
            mode = self.insertion_mode

    # Tree construction helpers

    def _index_from_end(self, sequence, target):
        """The index of ``target`` found by searching ``sequence`` from the end.

        Insertions and the adoption agency look for nodes near the end of their
        list (foster-parented content sits immediately before the table), so
        searching backwards keeps these lookups cheap.
        """
        for index in range(len(sequence) - 1, -1, -1):
            if sequence[index] is target:
                return index
        return -1

    def _appropriate_place_for_inserting_node(self, override_target=None):
        """The appropriate place for inserting a node (13.2.6.1).

        Returns ``(target_parent, reference_child)``. Foster parenting is
        consulted when the flag is set and the target is a table, tbody,
        tfoot, thead or tr element. A target that is a template element
        redirects the insertion into its template contents.
        """
        target = self.stack[-1] if override_target is None else override_target
        reference = None
        if self.foster_parenting and target.local_name in _TABLE_FOSTER_TARGETS:
            last_table = None
            for element in reversed(self.stack):
                if element.local_name in ("table", "template"):
                    last_table = element
                    break
            if last_table is None:
                # Fragment case: insert into the root html element.
                return self.stack[0], None
            if last_table.local_name == "template":
                target = last_table
            elif last_table.parent is not None:
                target, reference = last_table.parent, last_table
            else:
                index = self._index_from_end(self.stack, last_table)
                target = self.stack[index - 1]
        if isinstance(target, TemplateElement):
            return target.content, None
        return target, reference

    def _insertion_location(self):
        """The appropriate place for inserting a node, without the foster scan."""
        target = self.stack[-1]
        if self.foster_parenting:
            return self._appropriate_place_for_inserting_node()
        if isinstance(target, TemplateElement):
            return target.content, None
        return target, None

    def _insert_before(self, parent, node, reference):
        """Insert a detached ``node`` before ``reference`` (or append it)."""
        if reference is None:
            return self._append_node(parent, node)
        if reference is node:
            return node
        if parent is self._open_text_parent and reference is self._open_text_reference:
            self._commit_text()
        index = self._index_from_end(parent.child_nodes, reference)
        if index < 0:
            # The reference was removed after the location was computed; the
            # spec drops the insertion in that case.
            return node
        node.parent = parent
        parent.child_nodes.insert(index, node)
        return node

    def _append_node(self, parent, node):
        """Append a fresh node, bypassing the public API's O(depth) validation."""
        if parent is self._open_text_parent and self._open_text_reference is None:
            # The pending text is no longer the last child.
            self._commit_text()
        node.parent = parent
        parent.child_nodes.append(node)
        return node

    def _insert_character(self, data):
        if not data:
            return
        target, reference = self._insertion_location()
        if isinstance(target, Document):
            # The DOM will not let Document nodes have Text node children.
            self._commit_text()
            return
        if self._open_text is not None:
            if (
                self._open_text_parent is target
                and self._open_text_reference is reference
            ):
                # Same insertion location: keep collecting. The data is
                # written once, when the run ends, so repeated flushes into one
                # node do not copy the growing string every time.
                self._open_text_pieces.append(data)
                return
            self._commit_text()
        children = target.child_nodes
        if reference is None:
            previous = children[-1] if children else None
        else:
            index = self._index_from_end(children, reference)
            previous = children[index - 1] if index > 0 else None
        if type(previous) is Text:
            text = previous
        else:
            text = Text("")
            self._insert_before(target, text, reference)
        self._open_text = text
        self._open_text_pieces = [data]
        self._open_text_parent = target
        self._open_text_reference = reference

    def _commit_text(self):
        """Write the buffered text into its Text node, if any."""
        text = self._open_text
        if text is None:
            return
        pieces = self._open_text_pieces
        self._open_text = None
        self._open_text_pieces = None
        self._open_text_parent = None
        self._open_text_reference = None
        data = "".join(pieces)
        if data:
            text.data += data

    def _flush_text(self):
        """Commit the text run unless its Text node is still being extended.

        Structural changes call this so pending text never ends up after a node
        that is inserted later, but a Text node that is still at its insertion
        location can keep its data buffered.
        """
        text = self._open_text
        if text is None:
            return
        if self._open_text_reference is None:
            parent = self._open_text_parent
            if (
                parent is not None
                and parent.child_nodes
                and parent.child_nodes[-1] is text
            ):
                return
        self._commit_text()

    def _insert_comment(self, data, parent=None):
        self._flush_text()
        if parent is None:
            parent, reference = self._insertion_location()
        else:
            reference = None
        self._insert_before(parent, Comment(data), reference)

    def _insert_element(self, token):
        """Create and insert an HTML element, then push it onto the stack."""
        self._flush_text()
        element = _create_element(token.name, token.attributes)
        parent, reference = self._insertion_location()
        self._insert_before(parent, element, reference)
        self._push(element)
        return element

    def _insert_named_element(self, name, attributes=None):
        self._flush_text()
        element = _create_element(name, attributes)
        parent, reference = self._insertion_location()
        self._insert_before(parent, element, reference)
        self._push(element)
        return element

    def _insert_void_element(self, token):
        self._flush_text()
        element = _create_element(token.name, token.attributes)
        parent, reference = self._insertion_location()
        self._insert_before(parent, element, reference)
        return element

    def _push(self, element):
        name = element.local_name
        if name == "p":
            self._open_p_count += 1
        elif name == "template":
            self._open_template_count += 1
        self.stack.append(element)
        self._open_element_set.add(element)

    def _pop(self):
        self._flush_text()
        element = self.stack.pop()
        self._open_element_set.discard(element)
        name = element.local_name
        if name == "p":
            self._open_p_count -= 1
        elif name == "template":
            self._open_template_count -= 1
        return element

    def _pop_until_name(self, name):
        self._flush_text()
        while self.stack:
            if self._pop().local_name == name:
                return

    def _pop_until_any(self, names):
        self._flush_text()
        while self.stack:
            if self._pop().local_name in names:
                return

    def _discard_from(self, index):
        """Pop the stack entries from ``index`` upwards."""
        self._flush_text()
        for element in self.stack[index:]:
            self._open_element_set.discard(element)
            name = element.local_name
            if name == "p":
                self._open_p_count -= 1
            elif name == "template":
                self._open_template_count -= 1
        del self.stack[index:]

    def _remove_from_stack(self, node):
        self._flush_text()
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index] is node:
                del self.stack[index]
                self._open_element_set.discard(node)
                name = node.local_name
                if name == "p":
                    self._open_p_count -= 1
                elif name == "template":
                    self._open_template_count -= 1
                return

    def _remove_stack_at(self, index):
        """Remove the stack entry at ``index``; return it."""
        element = self.stack.pop(index)
        self._open_element_set.discard(element)
        name = element.local_name
        if name == "p":
            self._open_p_count -= 1
        elif name == "template":
            self._open_template_count -= 1
        return element

    def _replace_stack_at(self, index, element):
        """Replace the stack entry at ``index`` with a fresh element."""
        removed = self.stack[index]
        self._open_element_set.discard(removed)
        name = removed.local_name
        if name == "p":
            self._open_p_count -= 1
        elif name == "template":
            self._open_template_count -= 1
        self.stack[index] = element
        self._open_element_set.add(element)
        name = element.local_name
        if name == "p":
            self._open_p_count += 1
        elif name == "template":
            self._open_template_count += 1

    def _insert_stack_at(self, index, element):
        """Insert a fresh element into the stack at ``index``."""
        self.stack.insert(index, element)
        self._open_element_set.add(element)
        name = element.local_name
        if name == "p":
            self._open_p_count += 1
        elif name == "template":
            self._open_template_count += 1

    def _has_in_scope(self, name, boundaries=_DEFAULT_SCOPE):
        # Fast path for the hot "p element in button scope" check: without an
        # open p element the scan cannot match. Keeping the count makes deeply
        # nested elements (divs, spans) linear instead of quadratic.
        if name == "p" and not self._open_p_count:
            return False
        for element in reversed(self.stack):
            element_name = element.local_name
            if element_name == name:
                return True
            if element_name in boundaries:
                return False
        return False

    def _has_any_in_scope(self, names, boundaries=_DEFAULT_SCOPE):
        for element in reversed(self.stack):
            element_name = element.local_name
            if element_name in names:
                return True
            if element_name in boundaries:
                return False
        return False

    def _has_element_in_scope(self, target, boundaries=_DEFAULT_SCOPE):
        for element in reversed(self.stack):
            if element is target:
                return True
            if element.local_name in boundaries:
                return False
        return False

    def _generate_implied_end_tags(self, exclude=None):
        while self.stack:
            name = self.stack[-1].local_name
            if name not in _IMPLIED_END_TAGS or name == exclude:
                return
            self._pop()

    def _generate_all_implied_end_tags_thoroughly(self):
        while self.stack:
            if self.stack[-1].local_name not in _ALL_IMPLIED_END_TAGS:
                return
            self._pop()

    def _close_p_element(self):
        self._generate_implied_end_tags(exclude="p")
        self._pop_until_name("p")

    def _close_p_in_button_scope(self):
        if self._has_in_scope("p", _BUTTON_SCOPE):
            self._close_p_element()

    # The list of active formatting elements (13.2.4.3)

    def _push_active_formatting(self, element, token):
        """Push an element onto the list, applying the Noah's Ark clause."""
        entries = self.active_formatting
        name = token.name
        attributes = token.attributes
        key = (name, frozenset(attributes.items()))
        counts = self._formatting_counts[-1]
        if counts.get(key, 0) >= 3:
            # Three identical entries after the last marker are enough, so drop
            # the earliest one.
            matches = 0
            for index in range(len(entries) - 1, -1, -1):
                entry = entries[index]
                if entry is _MARKER:
                    break
                if entry.name == name and entry.attributes == attributes:
                    matches += 1
                    if matches == 3:
                        del entries[index]
                        counts[key] -= 1
                        break
        entries.append(_FormattingEntry(element, name, attributes))
        counts[key] = counts.get(key, 0) + 1

    def _register_formatting_entry(self, entry):
        key = _formatting_key(entry)
        counts = self._formatting_counts[-1]
        counts[key] = counts.get(key, 0) + 1

    def _unregister_formatting_entry(self, entry):
        key = _formatting_key(entry)
        counts = self._formatting_counts[-1]
        remaining = counts.get(key, 0) - 1
        if remaining > 0:
            counts[key] = remaining
        else:
            counts.pop(key, None)

    def _delete_active_formatting_at(self, index):
        entry = self.active_formatting[index]
        del self.active_formatting[index]
        self._unregister_formatting_entry(entry)
        return entry

    def _insert_active_formatting_at(self, index, entry):
        self.active_formatting.insert(index, entry)
        self._register_formatting_entry(entry)
        return entry

    def _reconstruct_active_formatting(self):
        """Reconstruct the active formatting elements (13.2.4.3)."""
        entries = self.active_formatting
        if not entries:
            return
        entry = entries[-1]
        if entry is _MARKER or entry.element in self._open_element_set:
            return
        # Rewind: find the last entry that is a marker or still open.
        index = len(entries) - 1
        while index > 0:
            index -= 1
            entry = entries[index]
            if entry is _MARKER or entry.element in self._open_element_set:
                index += 1
                break
        # Create: recreate each entry from there on, in place.
        while index < len(entries):
            entry = entries[index]
            element = self._insert_named_element(entry.name, entry.attributes)
            entries[index] = entry.replaced_by(element)
            index += 1

    def _clear_active_formatting_to_marker(self):
        """Clear the list of active formatting elements up to the last marker."""
        entries = self.active_formatting
        while entries:
            entry = entries.pop()
            if entry is _MARKER:
                if len(self._formatting_counts) > 1:
                    self._formatting_counts.pop()
                return
            self._unregister_formatting_entry(entry)

    def _find_active_formatting(self, name):
        """The last entry with ``name`` after the last marker, or ``None``."""
        for entry in reversed(self.active_formatting):
            if entry is _MARKER:
                return None
            if entry.name == name:
                return entry
        return None

    def _push_marker(self):
        self.active_formatting.append(_MARKER)
        self._formatting_counts.append({})

    def _parsing_template_contents(self):
        """Whether the parser is parsing template contents (13.2.4.2)."""
        context = self.fragment_context_element
        if self._open_template_count:
            return True
        return context is not None and context.local_name == "template"

    def _pop_template_insertion_mode(self):
        if self.template_insertion_modes:
            self.template_insertion_modes.pop()

    def _generic_text_element(self, token, state):
        """The generic RCDATA and raw text element parsing algorithm (13.2.6.2)."""
        self._insert_element(token)
        self.tokenizer.state = state
        self.tokenizer.last_start_tag = token.name
        self.original_insertion_mode = self.insertion_mode
        self.insertion_mode = self._text

    def _reset_insertion_mode(self):
        """Reset the insertion mode appropriately (13.2.4.1)."""
        last = False
        index = len(self.stack) - 1
        while True:
            node = self.stack[index]
            if index == 0:
                last = True
                if self.fragment_context_element is not None:
                    node = self.fragment_context_element
            name = node.local_name
            if name in ("td", "th") and not last:
                return self._in_cell
            if name == "tr":
                return self._in_row
            if name in _TABLE_SECTIONS:
                return self._in_table_body
            if name == "caption":
                return self._in_caption
            if name == "colgroup":
                return self._in_column_group
            if name == "table":
                return self._in_table
            if name == "template":
                if self.template_insertion_modes:
                    return self.template_insertion_modes[-1]
                return self._in_body
            if name == "head" and not last:
                return self._in_head
            if name == "body":
                return self._in_body
            if name == "frameset":
                return self._in_frameset
            if name == "html":
                if self.head_element_pointer is None:
                    return self._before_head
                return self._after_head
            if last:
                return self._in_body
            index -= 1

    # 13.2.6.4.1 The "initial" insertion mode

    def _initial(self, token):
        token_type = type(token)
        if token_type is Character:
            _, rest = _split_whitespace(token.data)
            if not rest:
                return False
            token.data = rest
            self.document.mode = "quirks"
            self.insertion_mode = self._before_html
            return True
        if token_type is CommentToken:
            self._append_node(self.document, Comment(token.data))
            return False
        if token_type is Doctype:
            if self.document.doctype is None and self.document.document_element is None:
                self._append_node(
                    self.document,
                    DocumentType(
                        token.name or "",
                        token.public_id or "",
                        token.system_id or "",
                    ),
                )
            self.document.mode = _doctype_mode(token)
            self.insertion_mode = self._before_html
            return False
        self.document.mode = "quirks"
        self.insertion_mode = self._before_html
        return True

    # 13.2.6.4.2 The "before html" insertion mode

    def _before_html(self, token):
        token_type = type(token)
        if token_type is Doctype:
            return False
        if token_type is CommentToken:
            self._append_node(self.document, Comment(token.data))
            return False
        if token_type is Character:
            _, rest = _split_whitespace(token.data)
            if not rest:
                return False
            token.data = rest
        elif token_type is StartTag and token.name == "html":
            element = _create_element("html", token.attributes)
            self._append_node(self.document, element)
            self._push(element)
            self.insertion_mode = self._before_head
            return False
        elif token_type is EndTag and token.name not in (
            "head",
            "body",
            "html",
            "br",
        ):
            return False
        element = _create_element("html")
        self._append_node(self.document, element)
        self._push(element)
        self.insertion_mode = self._before_head
        return True

    # 13.2.6.4.3 The "before head" insertion mode

    def _before_head(self, token):
        token_type = type(token)
        if token_type is Character:
            _, rest = _split_whitespace(token.data)
            if not rest:
                return False
            token.data = rest
        elif token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        elif token_type is Doctype:
            return False
        elif token_type is StartTag:
            if token.name == "html":
                return self._in_body(token)
            if token.name == "head":
                element = self._insert_element(token)
                self.head_element_pointer = element
                self.insertion_mode = self._in_head
                return False
        elif token_type is EndTag and token.name not in (
            "head",
            "body",
            "html",
            "br",
        ):
            return False
        element = self._insert_named_element("head")
        self.head_element_pointer = element
        self.insertion_mode = self._in_head
        return True

    # 13.2.6.4.4 The "in head" insertion mode

    def _in_head(self, token):
        token_type = type(token)
        if token_type is Character:
            whitespace, rest = _split_whitespace(token.data)
            if whitespace:
                self._insert_character(whitespace)
            if not rest:
                return False
            token.data = rest
        elif token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        elif token_type is Doctype:
            return False
        elif token_type is StartTag:
            name = token.name
            if name == "html":
                return self._in_body(token)
            if name in ("base", "basefont", "bgsound", "link", "meta"):
                self._insert_void_element(token)
                return False
            if name == "title":
                self._generic_text_element(token, State.RCDATA)
                return False
            if name == "noscript":
                self._insert_element(token)
                self.insertion_mode = self._in_head_noscript
                return False
            if name in ("noframes", "style"):
                self._generic_text_element(token, State.RAWTEXT)
                return False
            if name == "script":
                self._generic_text_element(token, State.SCRIPT_DATA)
                return False
            if name == "template":
                self._insert_element(token)
                self._push_marker()
                self.frameset_ok = False
                self.insertion_mode = self._in_template
                self.template_insertion_modes.append(self._in_template)
                return False
            if name == "head":
                return False
        elif token_type is EndTag:
            name = token.name
            if name == "head":
                self._pop()
                self.insertion_mode = self._after_head
                return False
            if name == "template":
                if not self._open_template_count:
                    return False
                self._generate_all_implied_end_tags_thoroughly()
                self._pop_until_name("template")
                self._clear_active_formatting_to_marker()
                self._pop_template_insertion_mode()
                self.insertion_mode = self._reset_insertion_mode()
                return False
            # Any other end tag is ignored; only body, html and br act as
            # "anything else".
            if name not in ("body", "html", "br"):
                return False
        self._pop()
        self.insertion_mode = self._after_head
        return True

    # 13.2.6.4.5 The "in head noscript" insertion mode

    def _in_head_noscript(self, token):
        token_type = type(token)
        if token_type is Doctype:
            return False
        if token_type is StartTag:
            name = token.name
            if name == "html":
                return self._in_body(token)
            if name in (
                "basefont",
                "bgsound",
                "link",
                "meta",
                "noframes",
                "style",
            ):
                self._process_using(self._in_head, token)
                return False
            if name in ("head", "noscript"):
                return False
        elif token_type is EndTag:
            if token.name == "noscript":
                self._pop()
                self.insertion_mode = self._in_head
                return False
            if token.name != "br":
                return False
        elif token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        elif token_type is Character:
            whitespace, rest = _split_whitespace(token.data)
            if whitespace:
                self._insert_character(whitespace)
            if not rest:
                return False
            token.data = rest
        self._pop()
        self.insertion_mode = self._in_head
        return True

    # 13.2.6.4.6 The "after head" insertion mode

    def _after_head(self, token):
        token_type = type(token)
        if token_type is Character:
            whitespace, rest = _split_whitespace(token.data)
            if whitespace:
                self._insert_character(whitespace)
            if not rest:
                return False
            token.data = rest
        elif token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        elif token_type is Doctype:
            return False
        elif token_type is StartTag:
            name = token.name
            if name == "html":
                return self._in_body(token)
            if name == "body":
                self._insert_element(token)
                self.frameset_ok = False
                self.insertion_mode = self._in_body
                return False
            if name == "frameset":
                self._insert_element(token)
                self.insertion_mode = self._in_frameset
                return False
            if name in _HEAD_ELEMENTS:
                head = self.head_element_pointer
                self._push(head)
                self._process_using(self._in_head, token)
                self._remove_from_stack(head)
                return False
            if name == "head":
                return False
        elif token_type is EndTag:
            name = token.name
            if name == "template":
                self._process_using(self._in_head, token)
                return False
            if name not in ("body", "html", "br"):
                return False
        self._insert_named_element("body")
        self.frameset_ok = True
        self.insertion_mode = self._in_body
        return True

    # 13.2.6.4.7 The "in body" insertion mode

    def _in_body(self, token):
        token_type = type(token)
        if token_type is Character:
            return self._in_body_character(token)
        if token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        if token_type is Doctype:
            return False
        if token_type is StartTag:
            return self._in_body_start_tag(token)
        if token_type is EndTag:
            return self._in_body_end_tag(token)
        # End of file. An open template is closed by the "in template" rules.
        if self.template_insertion_modes:
            return self._in_template(token)
        return False

    def _in_body_character(self, token):
        data = token.data
        if "\x00" in data:
            data = data.replace("\x00", "")
            if not data:
                return False
            token.data = data
        self._reconstruct_active_formatting()
        self._insert_character(data)
        if not _is_whitespace(data):
            self.frameset_ok = False
        return False

    def _in_body_start_tag(self, token):
        name = token.name

        if name == "html":
            if not self._open_template_count:
                _merge_attributes(self.stack[0], token.attributes)
            return False

        if name in _HEAD_ELEMENTS:
            self._process_using(self._in_head, token)
            return False

        if name in _IGNORED_BODY_START_TAGS:
            return False

        if name == "body":
            if (
                len(self.stack) > 1
                and self.stack[1].local_name == "body"
                and not self._open_template_count
            ):
                self.frameset_ok = False
                _merge_attributes(self.stack[1], token.attributes)
            return False

        if name == "frameset":
            if len(self.stack) < 2 or self.stack[1].local_name != "body":
                return False
            if not self.frameset_ok:
                return False
            self._flush_text()
            body = self.stack[1]
            if body.parent is not None:
                body.remove()
            while len(self.stack) > 1:
                self._pop()
            self._insert_element(token)
            self.insertion_mode = self._in_frameset
            return False

        if name in _BLOCK_START_TAGS:
            self._close_p_in_button_scope()
            self._insert_element(token)
            return False

        if name in _HEADINGS:
            self._close_p_in_button_scope()
            if self.stack[-1].local_name in _HEADINGS:
                self._pop()
            self._insert_element(token)
            return False

        if name in ("pre", "listing"):
            self._close_p_in_button_scope()
            self._insert_element(token)
            self._drop_next_lf = True
            self.frameset_ok = False
            return False

        if name == "form":
            parsing_template_contents = self._parsing_template_contents()
            if self.form_element_pointer is not None and not parsing_template_contents:
                return False
            self._close_p_in_button_scope()
            element = self._insert_element(token)
            if not parsing_template_contents:
                self.form_element_pointer = element
            return False

        if name == "li":
            self.frameset_ok = False
            self._close_item(frozenset({"li"}))
            self._close_p_in_button_scope()
            self._insert_element(token)
            return False

        if name in ("dd", "dt"):
            self.frameset_ok = False
            self._close_item(frozenset({"dd", "dt"}))
            self._close_p_in_button_scope()
            self._insert_element(token)
            return False

        if name == "plaintext":
            self._close_p_in_button_scope()
            self._insert_element(token)
            self.tokenizer.state = State.PLAINTEXT
            self.tokenizer.last_start_tag = name
            return False

        if name == "button":
            if self._has_in_scope("button"):
                self._generate_implied_end_tags()
                self._pop_until_name("button")
            self._reconstruct_active_formatting()
            self._insert_element(token)
            self.frameset_ok = False
            return False

        if name == "table":
            if self.document.mode != "quirks":
                self._close_p_in_button_scope()
            self._insert_element(token)
            self.frameset_ok = False
            self.insertion_mode = self._in_table
            return False

        if name in ("area", "br", "embed", "img", "keygen", "wbr"):
            self._reconstruct_active_formatting()
            self._insert_void_element(token)
            self.frameset_ok = False
            return False

        if name == "input":
            if self._fragment_context_is("select"):
                return False
            if self._has_in_scope("select"):
                self._pop_until_name("select")
            self._reconstruct_active_formatting()
            self._insert_void_element(token)
            if token.attributes.get("type", "").lower() != "hidden":
                self.frameset_ok = False
            return False

        if name in ("param", "source", "track"):
            self._insert_void_element(token)
            return False

        if name == "hr":
            self._close_p_in_button_scope()
            if self._has_in_scope("select"):
                self._generate_implied_end_tags()
            self._insert_void_element(token)
            self.frameset_ok = False
            return False

        if name == "image":
            token.name = "img"
            return True

        if name == "textarea":
            self._insert_element(token)
            self._drop_next_lf = True
            self.tokenizer.state = State.RCDATA
            self.tokenizer.last_start_tag = name
            self.original_insertion_mode = self.insertion_mode
            self.frameset_ok = False
            self.insertion_mode = self._text
            return False

        if name == "xmp":
            self._close_p_in_button_scope()
            self._reconstruct_active_formatting()
            self.frameset_ok = False
            self._generic_text_element(token, State.RAWTEXT)
            return False

        if name == "iframe":
            self.frameset_ok = False
            self._generic_text_element(token, State.RAWTEXT)
            return False

        if name == "noembed":
            self._generic_text_element(token, State.RAWTEXT)
            return False

        if name == "select":
            if self._fragment_context_is("select"):
                return False
            if self._has_in_scope("select"):
                self._pop_until_name("select")
                return False
            self._reconstruct_active_formatting()
            self._insert_element(token)
            self.frameset_ok = False
            return False

        if name in ("option", "optgroup"):
            if self._has_in_scope("select"):
                self._generate_implied_end_tags(
                    exclude="optgroup" if name == "option" else None
                )
            elif self.stack[-1].local_name == "option":
                self._pop()
            self._reconstruct_active_formatting()
            self._insert_element(token)
            return False

        if name in ("rb", "rtc"):
            if self._has_in_scope("ruby"):
                self._generate_implied_end_tags()
            self._insert_element(token)
            return False

        if name in ("rp", "rt"):
            if self._has_in_scope("ruby"):
                self._generate_implied_end_tags(exclude="rtc")
            self._insert_element(token)
            return False

        if name == "a":
            existing = self._find_active_formatting("a")
            if existing is not None:
                existing_element = existing.element
                self._adoption_agency(token)
                index = self._active_formatting_index(existing_element)
                if index is not None:
                    self._delete_active_formatting_at(index)
                if existing_element in self._open_element_set:
                    self._remove_from_stack(existing_element)
            self._reconstruct_active_formatting()
            element = self._insert_element(token)
            self._push_active_formatting(element, token)
            return False

        if name in _FORMATTING_START_ELEMENTS:
            self._reconstruct_active_formatting()
            element = self._insert_element(token)
            self._push_active_formatting(element, token)
            return False

        if name == "nobr":
            self._reconstruct_active_formatting()
            if self._has_in_scope("nobr"):
                self._adoption_agency(token)
                self._reconstruct_active_formatting()
            element = self._insert_element(token)
            self._push_active_formatting(element, token)
            return False

        if name in _FORMATTING_MARKER_ELEMENTS:
            self._reconstruct_active_formatting()
            self._insert_element(token)
            self._push_marker()
            self.frameset_ok = False
            return False

        if name in ("math", "svg"):
            # Interim until step 6e: foreign elements are ordinary HTML elements.
            self._reconstruct_active_formatting()
            self._insert_element(token)
            return False

        self._reconstruct_active_formatting()
        self._insert_element(token)
        return False

    def _in_body_end_tag(self, token):
        name = token.name

        if name == "body":
            if self._has_in_scope("body"):
                self.insertion_mode = self._after_body
            return False

        if name == "html":
            if not self._has_in_scope("body"):
                return False
            self.insertion_mode = self._after_body
            return True

        if name == "template":
            self._process_using(self._in_head, token)
            return False

        if name in _BLOCK_END_TAGS:
            if not self._has_in_scope(name):
                return False
            self._generate_implied_end_tags()
            self._pop_until_name(name)
            return False

        if name == "form":
            if self._parsing_template_contents():
                if not self._has_in_scope("form"):
                    return False
                self._generate_implied_end_tags()
                self._pop_until_name("form")
                return False
            node = self.form_element_pointer
            self.form_element_pointer = None
            if node is None or not self._has_element_in_scope(node):
                return False
            self._generate_implied_end_tags()
            self._remove_from_stack(node)
            return False

        if name == "p":
            if not self._has_in_scope("p", _BUTTON_SCOPE):
                self._insert_named_element("p")
            self._close_p_element()
            return False

        if name == "li":
            if not self._has_in_scope("li", _LIST_ITEM_SCOPE):
                return False
            self._generate_implied_end_tags(exclude="li")
            self._pop_until_name("li")
            return False

        if name in ("dd", "dt"):
            if not self._has_in_scope(name):
                return False
            self._generate_implied_end_tags(exclude=name)
            self._pop_until_name(name)
            return False

        if name in _HEADINGS:
            if not self._has_any_in_scope(_HEADINGS):
                return False
            self._generate_implied_end_tags()
            self._pop_until_any(_HEADINGS)
            return False

        if name in _FORMATTING_ELEMENTS:
            self._adoption_agency(token)
            return False

        if name in _FORMATTING_MARKER_ELEMENTS:
            if not self._has_in_scope(name):
                return False
            self._generate_implied_end_tags()
            self._pop_until_name(name)
            self._clear_active_formatting_to_marker()
            return False

        if name == "br":
            self._reconstruct_active_formatting()
            self._insert_void_element(StartTag("br", {}))
            self.frameset_ok = False
            return False

        # Any other end tag.
        return self._any_other_end_tag(name)

    def _close_item(self, names):
        """The "close the previous list item" loop shared by li, dd and dt."""
        index = len(self.stack) - 1
        while index >= 0:
            element = self.stack[index]
            name = element.local_name
            if name in names:
                self._generate_implied_end_tags(exclude=name)
                self._pop_until_any(names)
                return
            if name in _SPECIAL and name not in ("address", "div", "p"):
                return
            index -= 1

    def _any_other_end_tag(self, name):
        for index in range(len(self.stack) - 1, -1, -1):
            element_name = self.stack[index].local_name
            if element_name == name:
                self._generate_implied_end_tags(exclude=name)
                self._discard_from(index)
                return False
            if element_name in _SPECIAL:
                return False
        return False

    def _detach_node(self, node):
        """Remove a node from its parent, keeping the parent's child list order."""
        parent = node.parent
        if parent is None:
            return
        if parent is self._open_text_parent and node is self._open_text_reference:
            self._commit_text()
        index = self._index_from_end(parent.child_nodes, node)
        if index >= 0:
            del parent.child_nodes[index]
        node.parent = None

    def _move_children(self, source, target):
        """Move all children of ``source`` to ``target`` in one list operation."""
        if source is self._open_text_parent:
            self._commit_text()
        children = source.child_nodes
        if not children:
            return
        if target is self._open_text_parent and self._open_text_reference is None:
            self._commit_text()
        source.child_nodes = []
        target.child_nodes = children
        for child in children:
            child.parent = target

    def _active_formatting_index(self, element):
        """The index of the entry for ``element`` in the list, or ``None``."""
        entries = self.active_formatting
        for index in range(len(entries) - 1, -1, -1):
            entry = entries[index]
            if entry is not _MARKER and entry.element is element:
                return index
        return None

    def _remove_active_formatting(self, entry):
        """Remove one formatting entry, searching the list from its end."""
        index = self._index_from_end(self.active_formatting, entry)
        if index >= 0:
            self._delete_active_formatting_at(index)
        return index

    def _create_element_for_entry(self, entry):
        """Create a detached element for the token the entry was created from."""
        return _create_element(entry.name, entry.attributes)

    def _adoption_agency(self, token):
        """The adoption agency algorithm (13.2.6.4.7), step by step."""
        subject = token.name

        # Step 2: the current node is already the subject and not in the list.
        if (
            self.stack
            and self.stack[-1].local_name == subject
            and self._active_formatting_index(self.stack[-1]) is None
        ):
            self._pop()
            return

        self._flush_text()

        # Step 3: the outer loop counter.
        outer_loop_counter = 0

        while True:
            # Step 4.1: give up after eight passes.
            if outer_loop_counter >= 8:
                return
            # Step 4.2
            outer_loop_counter += 1

            # Step 4.3: the last formatting element after the last marker.
            entry = self._find_active_formatting(subject)
            if entry is None:
                self._any_other_end_tag(subject)
                return
            formatting_element = entry.element

            formatting_index = self._index_from_end(self.stack, formatting_element)

            # Step 4.4: not in the stack, so drop it from the list.
            if formatting_index < 0:
                self._remove_active_formatting(entry)
                return

            # Step 4.5: in the stack but not in scope, so ignore the token.
            if not self._has_element_in_scope(formatting_element):
                return

            # Step 4.6: formattingElement is not the current node (parse error).

            # Step 4.7: the topmost special element below the formatting element.
            furthest_block = None
            for element in self.stack[formatting_index + 1 :]:
                if element.local_name in _SPECIAL:
                    furthest_block = element
                    break

            # Step 4.8: no furthest block, so close the formatting element.
            if furthest_block is None:
                while self.stack:
                    if self._pop() is formatting_element:
                        break
                self._remove_active_formatting(entry)
                return

            # Step 4.9: the element immediately above the formatting element.
            common_ancestor = self.stack[formatting_index - 1]

            # Step 4.10: the bookmark, a position in the list of active
            # formatting elements, kept up to date as entries move.
            bookmark = self._index_from_end(self.active_formatting, entry)

            # Step 4.11: node and lastNode start at the furthest block.
            node = furthest_block
            last_node = furthest_block

            # Step 4.12: the inner loop counter.
            inner_loop_counter = 0
            bookmark_moved = False
            stack_index = self._index_from_end(self.stack, furthest_block)

            while True:
                # Step 4.13.1
                inner_loop_counter += 1
                # Step 4.13.2: the element immediately above node.
                stack_index -= 1
                node = self.stack[stack_index]

                # Step 4.13.3
                if node is formatting_element:
                    break

                # Step 4.13.4: beyond the third pass, drop it from the list.
                node_entry_index = self._active_formatting_index(node)
                if inner_loop_counter > 3 and node_entry_index is not None:
                    self._delete_active_formatting_at(node_entry_index)
                    if node_entry_index < bookmark:
                        bookmark -= 1
                    node_entry_index = None

                # Step 4.13.5: not in the list, so remove it from the stack.
                if node_entry_index is None:
                    self._remove_stack_at(stack_index)
                    continue

                # Step 4.13.6: recreate the element for its token and replace
                # it in both the list and the stack.
                node_entry = self.active_formatting[node_entry_index]
                clone = self._create_element_for_entry(node_entry)
                self.active_formatting[node_entry_index] = node_entry.replaced_by(clone)
                self._replace_stack_at(stack_index, clone)
                node = clone

                # Step 4.13.7: the bookmark goes after the first new element.
                if not bookmark_moved:
                    bookmark = node_entry_index + 1
                    bookmark_moved = True

                # Step 4.13.8: attach the previous last node to this one.
                if last_node is not None:
                    self._detach_node(last_node)
                    self._append_node(node, last_node)
                last_node = node

            # Step 4.14: insert lastNode at the appropriate place for inserting
            # a node, using the common ancestor as the override target.
            target, reference = self._appropriate_place_for_inserting_node(
                common_ancestor
            )
            self._detach_node(last_node)
            self._insert_before(target, last_node, reference)

            # Step 4.15: a new element for the formatting element's token.
            new_element = self._create_element_for_entry(entry)

            # Step 4.16: replace the formatting element with the new element
            # in the list, at the bookmark.
            removed_index = self._active_formatting_index(formatting_element)
            if removed_index is not None:
                self._delete_active_formatting_at(removed_index)
                if removed_index < bookmark:
                    bookmark -= 1
            self._insert_active_formatting_at(bookmark, entry.replaced_by(new_element))

            # Step 4.17: replace the formatting element with the new element in
            # the stack, immediately below the furthest block.
            self._remove_from_stack(formatting_element)
            furthest_index = self._index_from_end(self.stack, furthest_block)
            self._insert_stack_at(furthest_index + 1, new_element)

            # Step 4.18: move the furthest block's children to the new element.
            self._move_children(furthest_block, new_element)

            # Step 4.19: insert the new element into the furthest block.
            self._append_node(furthest_block, new_element)

    # 13.2.6.4.8 The "text" insertion mode

    def _text(self, token):
        token_type = type(token)
        if token_type is Character:
            self._insert_character(token.data)
            return False
        if token is _EOF:
            self._pop()
            self.insertion_mode = self.original_insertion_mode
            return True
        if token_type is EndTag and token.name == "script":
            # Scripting is disabled: there is no script to prepare or run.
            self._pop()
            self.insertion_mode = self.original_insertion_mode
            return False
        if token_type is EndTag:
            self._pop()
            self.insertion_mode = self.original_insertion_mode
            return False
        return False

    # 13.2.6.4.9 The "in table" insertion mode

    def _in_table(self, token):
        token_type = type(token)
        if token_type is Character:
            if self.stack[-1].local_name in _TABLE_TEXT_CURRENT_NODES:
                self._pending_table_text = []
                self.original_insertion_mode = self.insertion_mode
                self.insertion_mode = self._in_table_text
                return True
        elif token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        elif token_type is Doctype:
            return False
        elif token_type is StartTag:
            name = token.name
            if name == "caption":
                self._clear_stack_to_table_context()
                self._push_marker()
                self._insert_element(token)
                self.insertion_mode = self._in_caption
                return False
            if name == "colgroup":
                self._clear_stack_to_table_context()
                self._insert_element(token)
                self.insertion_mode = self._in_column_group
                return False
            if name == "col":
                self._clear_stack_to_table_context()
                self._insert_named_element("colgroup")
                self.insertion_mode = self._in_column_group
                return True
            if name in _TABLE_SECTIONS:
                self._clear_stack_to_table_context()
                self._insert_element(token)
                self.insertion_mode = self._in_table_body
                return False
            if name in ("td", "th", "tr"):
                self._clear_stack_to_table_context()
                self._insert_named_element("tbody")
                self.insertion_mode = self._in_table_body
                return True
            if name == "table":
                if not self._has_in_scope("table", _TABLE_SCOPE):
                    return False
                self._pop_until_name("table")
                self.insertion_mode = self._reset_insertion_mode()
                return True
            if name in ("style", "script", "template"):
                self._process_using(self._in_head, token)
                return False
            if name == "input":
                if token.attributes.get("type", "").lower() == "hidden":
                    self._insert_void_element(token)
                    return False
            elif name == "form":
                parsing_template_contents = self._parsing_template_contents()
                if (
                    self.form_element_pointer is not None
                    and not parsing_template_contents
                ):
                    return False
                element = self._insert_element(token)
                if not parsing_template_contents:
                    self.form_element_pointer = element
                self._pop()
                return False
        elif token_type is EndTag:
            name = token.name
            if name == "table":
                if not self._has_in_scope("table", _TABLE_SCOPE):
                    return False
                self._pop_until_name("table")
                self.insertion_mode = self._reset_insertion_mode()
                return False
            if name == "template":
                self._process_using(self._in_head, token)
                return False
            if name in (
                "body",
                "caption",
                "col",
                "colgroup",
                "html",
                "tbody",
                "td",
                "tfoot",
                "th",
                "thead",
                "tr",
            ):
                return False
        elif token is _EOF:
            self._process_using(self._in_body, token)
            return False
        self.foster_parenting = True
        try:
            self._process_using(self._in_body, token)
        finally:
            self.foster_parenting = False
        return False

    # 13.2.6.4.10 The "in table text" insertion mode

    def _in_table_text(self, token):
        if type(token) is Character:
            data = token.data.replace("\x00", "")
            if data:
                self._pending_table_text.append(data)
            return False
        pending = self._pending_table_text or []
        self._pending_table_text = None
        data = "".join(pending)
        if data and not _is_whitespace(data):
            self.foster_parenting = True
            try:
                self._process_using(self._in_body, Character(data))
            finally:
                self.foster_parenting = False
        else:
            self._insert_character(data)
        self._commit_text()
        self.insertion_mode = self.original_insertion_mode
        return True

    # 13.2.6.4.11 The "in caption" insertion mode

    def _in_caption(self, token):
        token_type = type(token)
        if token_type is EndTag and token.name == "caption":
            if not self._has_in_scope("caption", _TABLE_SCOPE):
                return False
            self._close_caption()
            return False
        if (token_type is StartTag and token.name in _CAPTION_CLOSERS) or (
            token_type is EndTag and token.name == "table"
        ):
            if not self._has_in_scope("caption", _TABLE_SCOPE):
                return False
            self._close_caption()
            return True
        if token_type is EndTag and token.name in (
            "body",
            "col",
            "colgroup",
            "html",
            "tbody",
            "td",
            "tfoot",
            "th",
            "thead",
            "tr",
        ):
            return False
        self._process_using(self._in_body, token)
        return False

    def _close_caption(self):
        self._generate_implied_end_tags()
        self._pop_until_name("caption")
        self._clear_active_formatting_to_marker()
        self.insertion_mode = self._in_table

    # 13.2.6.4.12 The "in column group" insertion mode

    def _in_column_group(self, token):
        token_type = type(token)
        if token_type is Character:
            whitespace, rest = _split_whitespace(token.data)
            if whitespace:
                self._insert_character(whitespace)
            if not rest:
                return False
            token.data = rest
        elif token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        elif token_type is Doctype:
            return False
        elif token_type is StartTag:
            name = token.name
            if name == "html":
                return self._in_body(token)
            if name == "col":
                self._insert_void_element(token)
                return False
            if name == "template":
                self._process_using(self._in_head, token)
                return False
        elif token_type is EndTag:
            name = token.name
            if name == "colgroup":
                if self.stack[-1].local_name != "colgroup":
                    return False
                self._pop()
                self.insertion_mode = self._in_table
                return False
            if name == "col":
                return False
            if name == "template":
                self._process_using(self._in_head, token)
                return False
        elif token is _EOF:
            self._process_using(self._in_body, token)
            return False
        if self.stack[-1].local_name != "colgroup":
            return False
        self._pop()
        self.insertion_mode = self._in_table
        return True

    # 13.2.6.4.13 The "in table body" insertion mode

    def _in_table_body(self, token):
        token_type = type(token)
        if token_type is StartTag:
            name = token.name
            if name == "tr":
                self._clear_stack_to_table_body_context()
                self._insert_element(token)
                self.insertion_mode = self._in_row
                return False
            if name in ("th", "td"):
                self._clear_stack_to_table_body_context()
                self._insert_named_element("tr")
                self.insertion_mode = self._in_row
                return True
        elif token_type is EndTag:
            name = token.name
            if name in _TABLE_SECTIONS:
                if not self._has_in_scope(name, _TABLE_SCOPE):
                    return False
                self._clear_stack_to_table_body_context()
                self._pop()
                self.insertion_mode = self._in_table
                return False
            if name in (
                "body",
                "caption",
                "col",
                "colgroup",
                "html",
                "td",
                "th",
                "tr",
            ):
                return False
        if (token_type is StartTag and token.name in _TABLE_BODY_CLOSERS) or (
            token_type is EndTag and token.name == "table"
        ):
            if not self._has_any_in_scope(_TABLE_SECTIONS, _TABLE_SCOPE):
                return False
            self._clear_stack_to_table_body_context()
            self._pop()
            self.insertion_mode = self._in_table
            return True
        self._process_using(self._in_table, token)
        return False

    # 13.2.6.4.14 The "in row" insertion mode

    def _in_row(self, token):
        token_type = type(token)
        if token_type is StartTag:
            name = token.name
            if name in ("th", "td"):
                self._clear_stack_to_table_row_context()
                self._insert_element(token)
                self.insertion_mode = self._in_cell
                self._push_marker()
                return False
            if name in _ROW_CLOSERS:
                if not self._has_in_scope("tr", _TABLE_SCOPE):
                    return False
                self._clear_stack_to_table_row_context()
                self._pop()
                self.insertion_mode = self._in_table_body
                return True
        elif token_type is EndTag:
            name = token.name
            if name == "tr":
                if not self._has_in_scope("tr", _TABLE_SCOPE):
                    return False
                self._clear_stack_to_table_row_context()
                self._pop()
                self.insertion_mode = self._in_table_body
                return False
            if name == "table":
                if not self._has_in_scope("tr", _TABLE_SCOPE):
                    return False
                self._clear_stack_to_table_row_context()
                self._pop()
                self.insertion_mode = self._in_table_body
                return True
            if name in _TABLE_SECTIONS:
                if not self._has_in_scope(name, _TABLE_SCOPE):
                    return False
                if not self._has_in_scope("tr", _TABLE_SCOPE):
                    return False
                self._clear_stack_to_table_row_context()
                self._pop()
                self.insertion_mode = self._in_table_body
                return True
            if name in ("body", "caption", "col", "colgroup", "html", "td", "th"):
                return False
        self._process_using(self._in_table, token)
        return False

    # 13.2.6.4.15 The "in cell" insertion mode

    def _in_cell(self, token):
        token_type = type(token)
        if token_type is EndTag and token.name in ("td", "th"):
            if not self._has_in_scope(token.name, _TABLE_SCOPE):
                return False
            self._generate_implied_end_tags()
            self._pop_until_name(token.name)
            self._clear_active_formatting_to_marker()
            self.insertion_mode = self._in_row
            return False
        if token_type is StartTag and token.name in _CAPTION_CLOSERS:
            self._close_cell()
            return True
        if token_type is EndTag:
            name = token.name
            if name in ("body", "caption", "col", "colgroup", "html"):
                return False
            if name in ("table", "tbody", "tfoot", "thead", "tr"):
                if not self._has_in_scope(name, _TABLE_SCOPE):
                    return False
                self._close_cell()
                return True
        self._process_using(self._in_body, token)
        return False

    def _close_cell(self):
        self._generate_implied_end_tags()
        while len(self.stack) > 1:
            if self._pop().local_name in ("td", "th"):
                break
        self._clear_active_formatting_to_marker()
        self.insertion_mode = self._in_row

    # 13.2.6.4.16 The "in template" insertion mode

    def _in_template(self, token):
        token_type = type(token)
        if token is _EOF:
            if not self._open_template_count:
                return False
            self._pop_until_name("template")
            self._clear_active_formatting_to_marker()
            self._pop_template_insertion_mode()
            self.insertion_mode = self._reset_insertion_mode()
            return True
        if token_type in (Character, CommentToken, Doctype):
            self._process_using(self._in_body, token)
            return False
        if token_type is StartTag:
            name = token.name
            if name in _HEAD_ELEMENTS:
                self._process_using(self._in_head, token)
                return False
            if name in ("caption", "colgroup", "tbody", "tfoot", "thead"):
                mode = self._in_table
            elif name == "col":
                mode = self._in_column_group
            elif name == "tr":
                mode = self._in_table_body
            elif name in ("td", "th"):
                mode = self._in_row
            else:
                mode = self._in_body
            self._pop_template_insertion_mode()
            self.template_insertion_modes.append(mode)
            self.insertion_mode = mode
            return True
        if token_type is EndTag:
            if token.name == "template":
                self._process_using(self._in_head, token)
            return False
        return False

    # "Clear the stack back to a table / table body / table row context"

    def _clear_stack_to_table_context(self):
        while self.stack[-1].local_name not in _TABLE_CONTEXT:
            self._pop()

    def _clear_stack_to_table_body_context(self):
        while self.stack[-1].local_name not in _TABLE_BODY_CONTEXT:
            self._pop()

    def _clear_stack_to_table_row_context(self):
        while self.stack[-1].local_name not in _TABLE_ROW_CONTEXT:
            self._pop()

    # 13.2.6.4.17 The "after body" insertion mode

    def _after_body(self, token):
        token_type = type(token)
        if token is _EOF:
            self.stopped = True
            return False
        if token_type is Character:
            whitespace, rest = _split_whitespace(token.data)
            if whitespace:
                self._process_using(self._in_body, Character(whitespace))
            if not rest:
                return False
            token.data = rest
        elif token_type is CommentToken:
            self._insert_comment(token.data, parent=self.stack[0])
            return False
        elif token_type is Doctype:
            return False
        elif token_type is StartTag and token.name == "html":
            return self._in_body(token)
        elif token_type is EndTag and token.name == "html":
            if self.fragment_context_element is None:
                self.insertion_mode = self._after_after_body
            return False
        self.insertion_mode = self._in_body
        return True

    # 13.2.6.4.18 The "in frameset" insertion mode

    def _in_frameset(self, token):
        token_type = type(token)
        if token is _EOF:
            self.stopped = True
            return False
        if token_type is Character:
            whitespace = _whitespace_characters(token.data)
            if whitespace:
                self._insert_character(whitespace)
            return False
        if token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        if token_type is Doctype:
            return False
        if token_type is StartTag:
            name = token.name
            if name == "html":
                return self._in_body(token)
            if name == "frameset":
                self._insert_element(token)
                return False
            if name == "frame":
                self._insert_element(token)
                self._pop()
                return False
            if name == "noframes":
                self._process_using(self._in_head, token)
                return False
            return False
        if token_type is EndTag and token.name == "frameset":
            if self.stack[-1] is self.stack[0]:
                return False
            self._pop()
            if (
                self.fragment_context_element is None
                and self.stack[-1].local_name != "frameset"
            ):
                self.insertion_mode = self._after_frameset
            return False
        return False

    # 13.2.6.4.19 The "after frameset" insertion mode

    def _after_frameset(self, token):
        token_type = type(token)
        if token is _EOF:
            self.stopped = True
            return False
        if token_type is Character:
            whitespace = _whitespace_characters(token.data)
            if whitespace:
                self._insert_character(whitespace)
            return False
        if token_type is CommentToken:
            self._insert_comment(token.data)
            return False
        if token_type is Doctype:
            return False
        if token_type is StartTag:
            name = token.name
            if name == "html":
                return self._in_body(token)
            if name == "noframes":
                self._process_using(self._in_head, token)
                return False
            return False
        if token_type is EndTag and token.name == "html":
            self.insertion_mode = self._after_after_frameset
            return False
        return False

    # 13.2.6.4.20 The "after after body" insertion mode

    def _after_after_body(self, token):
        token_type = type(token)
        if token is _EOF:
            self.stopped = True
            return False
        if token_type is CommentToken:
            self._append_node(self.document, Comment(token.data))
            return False
        if token_type is Doctype:
            # Processed using the "in body" rules, which ignore it.
            return False
        if token_type is Character:
            whitespace, rest = _split_whitespace(token.data)
            if whitespace:
                self._process_using(self._in_body, Character(whitespace))
            if not rest:
                return False
            token.data = rest
        elif token_type is StartTag and token.name == "html":
            return self._in_body(token)
        self.insertion_mode = self._in_body
        return True

    # 13.2.6.4.21 The "after after frameset" insertion mode

    def _after_after_frameset(self, token):
        token_type = type(token)
        if token is _EOF:
            self.stopped = True
            return False
        if token_type is CommentToken:
            self._append_node(self.document, Comment(token.data))
            return False
        if token_type is Doctype:
            return False
        if token_type is Character:
            whitespace = _whitespace_characters(token.data)
            if whitespace:
                self._insert_character(whitespace)
            return False
        if token_type is StartTag:
            if token.name == "html":
                return self._in_body(token)
            if token.name == "noframes":
                self._process_using(self._in_head, token)
                return False
        return False
