"""The DOM node tree: Document, DocumentType, DocumentFragment, Element, Text and Comment.

Each node is a single Python object, so querying the same element twice returns the
same object. Elements implement the element protocol used by
``fastenough.css.selectors``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import Any, Self, cast

from fastenough.css import selectors

from .attributes import ClassList
from .errors import IndexSizeError, NotSupportedError
from .events import CustomEvent, Event, EventTarget, MouseEvent
from .mutation import (
    _OBSERVING,
    add_transient_observers,
    queue_record,
    run_checkpoint,
)
from .namespaces import HTML_NAMESPACE

_WHITESPACE = " \t\n\r\f"


_RECORDED_STATES = frozenset({"focus", "focus-visible", "focus-within", "target"})


class HierarchyRequestError(ValueError):
    """Raised when a tree operation would produce an invalid tree."""


class Node(EventTarget):
    """Base class of every node in the tree."""

    # _registrations is the registered observer list; like the event state of
    # EventTarget it stays unset until needed, so it costs the parser nothing.
    __slots__ = ("_index", "_registrations", "parent")

    def __init__(self) -> None:
        self.parent: ParentNode | None = None
        # A hint for _sibling: this node's position in its parent's child_nodes,
        # or stale. 0 is correct for a first child and merely stale otherwise.
        self._index: int = 0

    def _get_the_parent(self, event: Event) -> Node | None:
        return self.parent

    def _is_default_passive_target(self) -> bool:
        parent = self.parent
        if isinstance(self, Document) or isinstance(parent, Document):
            return True
        return (
            isinstance(self, Element)
            and self.local_name == "body"
            and parent is not None
            and isinstance(parent.parent, Document)
        )

    @property
    def parent_element(self) -> Element | None:
        """The parent if it is an Element, otherwise ``None``."""
        return self.parent if isinstance(self.parent, Element) else None

    @property
    def previous_sibling(self) -> Node | None:
        return self._sibling(-1)

    @property
    def next_sibling(self) -> Node | None:
        return self._sibling(1)

    @property
    def previous_element_sibling(self) -> Element | None:
        node = self.previous_sibling
        while node is not None and not isinstance(node, Element):
            node = node.previous_sibling
        return node

    @property
    def next_element_sibling(self) -> Element | None:
        node = self.next_sibling
        while node is not None and not isinstance(node, Element):
            node = node.next_sibling
        return node

    @property
    def text_content(self) -> str | None:
        return None

    @text_content.setter
    def text_content(self, value: str | None) -> None:
        pass  # A DocumentType has no text content to set.

    def remove(self) -> None:
        """Detach this node from its parent. Does nothing if it has none."""
        parent = self.parent
        if parent is not None:
            if _OBSERVING:
                parent._remove_observed(self)
            else:
                # The hint and the last child are tried before a scan.
                siblings = parent.child_nodes
                del siblings[_index_of(siblings, self)]
                self.parent = None

    def replace_with(self, *nodes: Node) -> None:
        """Replace this node with ``nodes``, in order.

        Does nothing when this node has no parent. A DocumentFragment in ``nodes``
        is replaced by its children.
        """
        parent = self.parent
        if parent is None:
            return
        reference = self.next_sibling
        while reference is not None and any(reference is node for node in nodes):
            reference = reference.next_sibling
        parent._validate_insertion_set(nodes, reference=reference, removed=self)
        if not _OBSERVING:
            self.remove()
            for node in nodes:
                parent._insert(node, reference)
            return
        # "Converting nodes into a node" moves several of them into a fragment.
        if len(nodes) == 1:
            node = nodes[0]
        else:
            node = DocumentFragment()
            for child in nodes:
                node._insert(child, None)
        if self.parent is parent:
            parent._replace(node, self)
        else:
            parent._insert(node, reference)

    def clone(self, deep: bool = False) -> Self:
        """Return a copy of this node, detached from any parent.

        A shallow clone has no children. A deep clone copies the whole subtree.
        """
        clone = self._shallow_clone()
        if deep and isinstance(self, ParentNode):
            for child in self.child_nodes:
                clone.append(child.clone(deep=True))
        return clone

    def _shallow_clone(self):
        return type(self)()

    def _sibling(self, step):
        if self.parent is None:
            return None
        siblings = self.parent.child_nodes
        index = self._index
        if index >= len(siblings) or siblings[index] is not self:
            # The hint is stale (child_nodes is edited directly in places, for
            # example by the tree builder). Renumber every child in one pass;
            # a full scan after one insertion then stays linear.
            for position, node in enumerate(siblings):
                node._index = position
            index = self._index
            if index >= len(siblings) or siblings[index] is not self:
                # Still no match: the node is not in the list. Fall back to
                # index() so a broken tree raises as it did before the hint.
                index = siblings.index(self)
        index += step
        return siblings[index] if 0 <= index < len(siblings) else None


class ParentNode(Node):
    """A node that can have children: Document, DocumentFragment or Element."""

    __slots__ = ("child_nodes",)

    def __init__(self) -> None:
        super().__init__()
        self.child_nodes: list[Node] = []

    @property
    def children(self) -> list[Element]:
        """Child elements only, in order."""
        return [node for node in self.child_nodes if isinstance(node, Element)]

    def element_children(self) -> Iterator[Element]:
        return (node for node in self.child_nodes if isinstance(node, Element))

    @property
    def text_content(self) -> str:
        """Concatenated data of every descendant Text node.

        Setting it replaces the children with one Text node, or with nothing
        for an empty string or ``None``. It does nothing on a Document.
        """
        return "".join(
            node.data for node in self.descendants() if isinstance(node, Text)
        )

    @text_content.setter
    def text_content(self, value: str | None) -> None:
        data = "" if value is None else str(value)
        self._replace_all(Text(data) if data else None)

    @property
    def child_text_content(self) -> str:
        """Concatenated data of direct child Text nodes only (DOM child text content)."""
        return "".join(node.data for node in self.child_nodes if isinstance(node, Text))

    def append(self, node: Node) -> Node:
        """Append ``node`` as the last child, moving it if it already has a parent.

        A DocumentFragment is replaced by its children, in order.
        """
        return self.insert_before(node, None)

    def insert_before(self, node: Node, reference: Node | None = None) -> Node:
        """Insert ``node`` before ``reference``, or append it when ``reference`` is None.

        A node that already has a parent is moved. A DocumentFragment is replaced
        by its children, in order, and is left empty. Raises
        ``HierarchyRequestError`` when the insertion would create a cycle, when
        ``reference`` is not a child of this node, or when the result would be an
        invalid tree. Validation happens before anything is changed.
        """
        if reference is not None and reference not in self.child_nodes:
            raise HierarchyRequestError("reference node is not a child of this node")
        if reference is node:
            if not _OBSERVING:
                return node
            # Removed and reinserted, which observers see.
            reference = node.next_sibling
        self._validate_insertion(node, reference=reference)
        self._insert(node, reference)
        return node

    def replace_child(self, new: Node, old: Node) -> Node:
        """Replace the child ``old`` with ``new`` and return ``old``.

        Raises ``HierarchyRequestError`` when ``old`` is not a child of this node
        or when inserting ``new`` would be invalid.
        """
        if old not in self.child_nodes:
            raise HierarchyRequestError("node to replace is not a child of this node")
        if new is old and not _OBSERVING:
            return old
        self._validate_insertion(new, reference=old, removed=old)
        self._replace(new, old)
        return old

    def descendants(self) -> Iterator[Node]:
        """Yield every descendant node in document order (not this node)."""
        stack = list(reversed(self.child_nodes))
        while stack:
            node = stack.pop()
            yield node
            if isinstance(node, ParentNode):
                stack.extend(reversed(node.child_nodes))

    def _document_mode(self) -> str:
        node: Node | None = self
        while node is not None:
            if isinstance(node, Document):
                return node.mode
            node = node.parent
        return "no-quirks"

    def query_selector(self, selector: str) -> Element | None:
        """Return the first descendant element matching ``selector``, or ``None``.

        An ``Element`` is its own scoping root: ``:scope`` and a top-level
        ``&`` match it, so ``query_selector(":scope > p")`` finds its child
        paragraphs. A ``Document`` or ``DocumentFragment`` passes no scope,
        and ``:scope`` means the tree root. Raises
        ``fastenough.css.selectors.SelectorError`` for an invalid selector.
        """
        scope = self if isinstance(self, Element) else None
        quirks = self._document_mode() == "quirks"
        return cast(
            Element | None,
            next(
                selectors.compile(selector).select(self, scope=scope, quirks=quirks),
                None,
            ),
        )

    def query_selector_all(self, selector: str) -> list[Element]:
        """Return every descendant element matching ``selector``, in document order.

        The scoping-root rules are those of ``query_selector``.
        """
        scope = self if isinstance(self, Element) else None
        quirks = self._document_mode() == "quirks"
        return cast(
            list[Element],
            list(selectors.compile(selector).select(self, scope=scope, quirks=quirks)),
        )

    def _insert(self, node, reference, suppress=False):
        """The DOM's "insert", without validation; returns the inserted nodes."""
        observed = bool(_OBSERVING)
        if not observed and not isinstance(node, DocumentFragment):
            # The parser-sized case: one node and nobody watching.
            if node.parent is not None:
                node.remove()
            if reference is None:
                self.child_nodes.append(node)
            else:
                self.child_nodes.insert(_index_of(self.child_nodes, reference), node)
            node.parent = self
            return (node,)
        if isinstance(node, DocumentFragment):
            nodes = list(node.child_nodes)
            if not nodes:
                return nodes
            node.child_nodes.clear()
            for child in nodes:
                child.parent = None
            if observed:
                add_transient_observers(nodes, node)
                queue_record("childList", node, removed=tuple(nodes))
        else:
            nodes = [node]
            node.remove()
        siblings = self.child_nodes
        if reference is None:
            previous = siblings[-1] if observed and siblings else None
            siblings.extend(nodes)
        else:
            index = _index_of(siblings, reference)
            previous = siblings[index - 1] if index else None
            siblings[index:index] = nodes
        for child in nodes:
            child.parent = self
        if observed and not suppress:
            queue_record(
                "childList",
                self,
                added=tuple(nodes),
                previous=previous,
                next=reference,
            )
        return nodes

    def _remove_observed(self, node, suppress=False):
        """The DOM's "remove", queueing for observers."""
        siblings = self.child_nodes
        index = _index_of(siblings, node)
        previous = siblings[index - 1] if index else None
        del siblings[index]
        following = siblings[index] if index < len(siblings) else None
        node.parent = None
        add_transient_observers((node,), self)
        if not suppress:
            queue_record(
                "childList", self, removed=(node,), previous=previous, next=following
            )

    def _replace(self, new, old):
        """The DOM's "replace" of the child ``old``, after validation."""
        reference = old.next_sibling
        if reference is new:
            reference = new.next_sibling
        if not _OBSERVING:
            old.remove()
            self._insert(new, reference)
            return
        previous = old.previous_sibling
        if previous is new:
            # As Chrome: the spec text would name the inserted node as its own
            # previous sibling.
            previous = new.previous_sibling
        new.remove()  # Adoption: a record on the old parent.
        removed = ()
        if old.parent is not None:  # None only when new is old.
            removed = (old,)
            self._remove_observed(old, suppress=True)
        added = self._insert(new, reference, suppress=True)
        queue_record(
            "childList",
            self,
            added=tuple(added),
            removed=removed,
            previous=previous,
            next=reference,
        )

    def _replace_all(self, node):
        """The DOM's "replace all": one record, linear in the children."""
        removed = tuple(self.child_nodes)
        self.child_nodes.clear()
        for child in removed:
            child.parent = None
        added = ()
        if _OBSERVING and removed:
            add_transient_observers(removed, self)
        if node is not None:
            added = tuple(self._insert(node, None, suppress=True))
        if _OBSERVING and (added or removed):
            queue_record("childList", self, added=added, removed=removed)

    def _validate_insertion(self, node, reference=None, removed=None):
        """Validate inserting one node before ``reference``, as if ``removed`` were gone."""
        self._validate_insertion_set((node,), reference=reference, removed=removed)

    def _validate_insertion_set(self, nodes, reference=None, removed=None):
        """Validate inserting several nodes at once, before mutating the tree."""
        effective = []
        for node in nodes:
            self._validate_node(node)
            if isinstance(node, DocumentFragment):
                for child in node.child_nodes:
                    self._validate_node(child)
                effective.extend(node.child_nodes)
            else:
                effective.append(node)
        if isinstance(self, Document):
            self._validate_document_children(
                self._prospective_children(effective, reference, removed)
            )

    def _validate_node(self, node):
        """Check that one node may be a child of this node, ignoring its siblings."""
        if not isinstance(node, Node):
            raise TypeError("expected a Node")
        if isinstance(node, Document):
            raise HierarchyRequestError("a Document cannot be a child node")
        if isinstance(node, DocumentType) and not isinstance(self, Document):
            raise HierarchyRequestError(
                "a DocumentType can only be a child of a Document"
            )
        if isinstance(node, Text) and isinstance(self, Document):
            raise HierarchyRequestError("a Document cannot have a Text child")
        ancestor = self
        while ancestor is not None:
            if ancestor is node:
                raise HierarchyRequestError(
                    "cannot insert a node into itself or its descendant"
                )
            ancestor = ancestor.parent

    def _prospective_children(self, nodes, reference, removed):
        """The child list this node would have after inserting ``nodes`` before ``reference``."""
        excluded = {id(child) for child in nodes}
        if removed is not None:
            excluded.add(id(removed))

        children = [child for child in self.child_nodes if id(child) not in excluded]
        if reference is None:
            index = len(children)
        elif id(reference) in excluded:
            original = self.child_nodes.index(reference)
            index = sum(
                1 for child in self.child_nodes[:original] if id(child) not in excluded
            )
        else:
            index = children.index(reference)
        children[index:index] = nodes
        return children

    def _validate_document_children(self, children):
        """Check the invariants of a Document's child list."""
        if any(isinstance(child, Text) for child in children):
            raise HierarchyRequestError("a Document cannot have a Text child")
        elements = [
            index for index, child in enumerate(children) if isinstance(child, Element)
        ]
        doctypes = [
            index
            for index, child in enumerate(children)
            if isinstance(child, DocumentType)
        ]
        if len(elements) > 1:
            raise HierarchyRequestError("a Document can have only one element child")
        if len(doctypes) > 1:
            raise HierarchyRequestError("a Document can have only one doctype child")
        if doctypes and elements and doctypes[0] > elements[0]:
            raise HierarchyRequestError(
                "a doctype must come before the document element"
            )


_NO_DOCUMENT_OPEN = (
    "document.write() without an insertion point would call document.open(), "
    "which is not supported"
)


class Document(ParentNode):
    """The root of a parsed HTML document."""

    __slots__ = (
        "_focus",
        "_focus_visible",
        "_parser",
        "_ready_state",
        "_scripting",
        "_target",
        "character_set",
        "mode",
    )

    def __init__(self) -> None:
        super().__init__()
        # "no-quirks", "quirks" or "limited-quirks", set from the DOCTYPE by the
        # tree builder's "initial" insertion mode.
        self.mode: str = "no-quirks"
        self.character_set: str = "UTF-8"
        # Set by dom.Parser: the parser while the document is loading, the
        # "current document readiness" and the scripting flag.
        self._parser = None
        self._ready_state = "complete"
        self._scripting = False
        # Interaction state that only a front end knows (``dom.state``).
        self._focus: Element | None = None
        self._focus_visible = False
        self._target: Element | None = None

    def __repr__(self) -> str:
        return "<Document>"

    def _shallow_clone(self):
        clone = Document()
        clone.mode = self.mode
        clone.character_set = self.character_set
        clone._scripting = self._scripting
        return clone

    @property
    def ready_state(self) -> str:
        """``"loading"``, ``"interactive"`` or ``"complete"``."""
        return self._ready_state

    def write(self, *text: str) -> None:
        """Insert ``text`` into the input of the parser, as ``document.write``.

        It works while a script runs from a :class:`~fastenough.dom.Parser`,
        where the text is parsed before the rest of the input. From a script
        that was loaded after the parser passed it (``defer``, ``async``) it
        does nothing. Anywhere else the standard would open a new document
        over this one (``document.open``), which is not supported.
        """
        self._write("".join(text))

    def writeln(self, *text: str) -> None:
        """:meth:`write` followed by a newline."""
        self._write("".join(text) + "\n")

    def _write(self, text: str) -> None:
        if self._parser is None:
            raise NotSupportedError(_NO_DOCUMENT_OPEN)
        self._parser._write(text)

    def create_element(self, name: str) -> Element:
        """Create a detached HTML element with a lowercase name."""
        _check_element_name(name, "element name")
        return _create_element(name)

    def create_element_ns(
        self, namespace_uri: str | None, qualified_name: str
    ) -> Element:
        """Create a detached element in ``namespace_uri``.

        The name keeps its case outside the HTML namespace, so
        ``create_element_ns(SVG_NAMESPACE, "foreignObject")`` has the local name
        ``foreignObject``. A qualified name with a prefix raises ``ValueError``:
        parsed elements never have one, so prefixes are not supported yet.
        """
        _check_element_name(qualified_name, "qualified name")
        if ":" in qualified_name:
            raise ValueError(
                f"prefixed qualified names are not supported: {qualified_name!r}"
            )
        return _create_element(qualified_name, namespace_uri=namespace_uri)

    def create_text_node(self, data: str) -> Text:
        """Create a detached Text node."""
        return Text(str(data))

    def create_comment(self, data: str) -> Comment:
        """Create a detached Comment node."""
        return Comment(str(data))

    def create_document_fragment(self) -> DocumentFragment:
        """Create a detached, empty DocumentFragment."""
        return DocumentFragment()

    @property
    def text_content(self) -> str:
        """Concatenated data of every descendant Text node; setting does nothing."""
        return super().text_content

    @text_content.setter
    def text_content(self, value: str | None) -> None:
        pass

    def create_event(self, interface: str) -> Event:
        """Create an uninitialized event (legacy); ``init_event`` sets it up."""
        cls = _EVENT_INTERFACES.get(interface.lower())
        if cls is None:
            raise NotSupportedError(f"unsupported event interface {interface!r}")
        event = cls("")
        event._initialized = False
        return event

    def notify_mutation_observers(self) -> None:
        """Run a microtask checkpoint: deliver this thread's pending records.

        Delivery is per thread, not per document, as in the DOM. Callbacks
        that cause new records are called again before this returns. Calling
        it from inside a callback does nothing.
        """
        run_checkpoint()

    @property
    def outer_html(self) -> str:
        """The HTML serialization of the document and its children."""
        from .serialize import serialize_children

        return serialize_children(self)

    @property
    def doctype(self) -> DocumentType | None:
        return next(
            (node for node in self.child_nodes if isinstance(node, DocumentType)), None
        )

    @property
    def document_element(self) -> Element | None:
        """The root element (``<html>``), or ``None``."""
        return next(self.element_children(), None)

    @property
    def head(self) -> Element | None:
        return self._html_child("head")

    @property
    def body(self) -> Element | None:
        return self._html_child("body")

    def _html_child(self, name):
        root = self.document_element
        if root is None:
            return None
        return next(
            (el for el in root.element_children() if el.local_name == name), None
        )


class Element(ParentNode):
    """An element in the tree.

    ``namespace_uri`` is the element's namespace URI, the HTML namespace by
    default. Only HTML elements lowercase their local name and their attribute
    names; foreign elements keep the case they are given, like
    ``foreignObject`` or ``viewBox``.
    """

    __slots__ = (
        "_attribute_namespaces",
        "_attributes",
        "_class_list",
        "computed_style",
        "local_name",
        "namespace_uri",
    )

    def __init__(
        self,
        local_name: str,
        attributes: Mapping[str, str] | None = None,
        namespace_uri: str | None = HTML_NAMESPACE,
    ) -> None:
        super().__init__()
        self.namespace_uri: str | None = namespace_uri
        if namespace_uri == HTML_NAMESPACE:
            self.local_name: str = local_name.lower()
            self._attributes: dict[str, str] = {
                name.lower(): value for name, value in (attributes or {}).items()
            }
        else:
            self.local_name = local_name
            self._attributes = dict(attributes or {})
        # Namespaced attributes are rare, so their namespaces live in a dict that
        # is created on first use.
        self._attribute_namespaces: dict[str, str] | None = None
        self._class_list: ClassList = ClassList(self)
        self.computed_style: dict[str, Any] = {}

    def __repr__(self) -> str:
        return f"<Element {self.local_name}>"

    @property
    def tag_name(self) -> str:
        """The tag name: the lowercase local name for HTML elements.

        Foreign elements keep the case of their local name, e.g.
        ``"foreignObject"``.
        """
        if self.namespace_uri == HTML_NAMESPACE:
            return self.local_name.lower()
        return self.local_name

    @property
    def attributes(self) -> MappingProxyType[str, str]:
        """Read-only mapping of qualified names to values, in source order."""
        return MappingProxyType(self._attributes)

    def get_attribute(self, name: str) -> str | None:
        if self.namespace_uri == HTML_NAMESPACE:
            name = name.lower()
        return self._attributes.get(name)

    def set_attribute(self, name: str, value: str) -> None:
        if self.namespace_uri == HTML_NAMESPACE:
            name = name.lower()
        if _OBSERVING:
            self._set_observed_attribute(name, str(value))
            return
        self._attributes[name] = str(value)
        if self._attribute_namespaces is not None:
            # The non-namespaced setter replaces the attribute, whatever
            # namespace it used to have.
            self._attribute_namespaces.pop(name, None)

    def _set_observed_attribute(self, name, value):
        old = self._attributes.get(name)
        local, namespace = self._record_name(name)
        self._attributes[name] = value
        if self._attribute_namespaces is not None:
            self._attribute_namespaces.pop(name, None)
        queue_record("attributes", self, name=local, namespace=namespace, old_value=old)

    def has_attribute(self, name: str) -> bool:
        if self.namespace_uri == HTML_NAMESPACE:
            name = name.lower()
        return name in self._attributes

    def remove_attribute(self, name: str) -> None:
        if self.namespace_uri == HTML_NAMESPACE:
            name = name.lower()
        old = None
        if _OBSERVING and name in self._attributes:
            old = self._attributes[name]
            local, namespace = self._record_name(name)
        self._attributes.pop(name, None)
        if self._attribute_namespaces is not None:
            self._attribute_namespaces.pop(name, None)
        if old is not None:
            queue_record(
                "attributes",
                self,
                name=local,
                namespace=namespace,
                old_value=old,
            )

    def _record_name(self, name):
        """The local name and namespace a mutation record gives ``name``."""
        namespace = self.attribute_namespace_uri(name)
        return (name.rpartition(":")[2] if namespace else name), namespace

    def set_attribute_ns(
        self, namespace_uri: str | None, qualified_name: str, value: str
    ) -> None:
        """Set ``qualified_name`` in ``namespace_uri`` to ``value``.

        Unlike ``set_attribute``, the name is never lowercased: the method
        follows the DOM's ``setAttributeNS``. A falsy namespace removes any
        namespace recorded for the name.
        """
        value = str(value)
        # Read once: another thread may start observing during this call.
        observed = bool(_OBSERVING)
        if observed:
            old = None
            if (self.attribute_namespace_uri(qualified_name) or None) == (
                namespace_uri or None
            ):
                old = self._attributes.get(qualified_name)
        self._attributes[qualified_name] = value
        if namespace_uri:
            if self._attribute_namespaces is None:
                self._attribute_namespaces = {}
            self._attribute_namespaces[qualified_name] = namespace_uri
        elif self._attribute_namespaces is not None:
            self._attribute_namespaces.pop(qualified_name, None)
        if observed:
            queue_record(
                "attributes",
                self,
                name=(
                    qualified_name.rpartition(":")[2]
                    if namespace_uri
                    else qualified_name
                ),
                namespace=namespace_uri or None,
                old_value=old,
            )

    def get_attribute_ns(
        self, namespace_uri: str | None, local_name: str
    ) -> str | None:
        """The value of the attribute with this namespace and local name."""
        if not namespace_uri:
            return self._attributes.get(local_name)
        for qualified_name, uri in (self._attribute_namespaces or {}).items():
            if uri == namespace_uri and qualified_name.rpartition(":")[2] == local_name:
                return self._attributes.get(qualified_name)
        return None

    def remove_attribute_ns(self, namespace_uri: str | None, local_name: str) -> None:
        """Remove the attribute with this namespace and local name, if any."""
        for name in self._attributes:
            namespace = self.attribute_namespace_uri(name)
            if (namespace or None) != (namespace_uri or None):
                continue
            if (name.rpartition(":")[2] if namespace else name) == local_name:
                break
        else:
            return
        old = self._attributes.pop(name)
        if self._attribute_namespaces is not None:
            self._attribute_namespaces.pop(name, None)
        if _OBSERVING:
            queue_record(
                "attributes",
                self,
                name=local_name,
                namespace=namespace_uri or None,
                old_value=old,
            )

    def attribute_namespace_uri(self, qualified_name: str) -> str | None:
        """The namespace URI recorded for ``qualified_name``, or ``None``.

        The name is the element's stored qualified name, without the HTML
        lowercasing that ``get_attribute`` applies.
        """
        if self._attribute_namespaces is None:
            return None
        return self._attribute_namespaces.get(qualified_name)

    def text_and_element_children(self) -> Iterator[str | Element]:
        """Child text data and child elements in tree order, for ``css``."""
        for node in self.child_nodes:
            if isinstance(node, Text):
                yield node.data
            elif isinstance(node, Element):
                yield node

    @property
    def id(self) -> str:
        return self._attributes.get("id", "")

    @property
    def class_list(self) -> ClassList:
        """A live, set-like view of the ``class`` attribute."""
        return self._class_list

    def matches(self, selector: str) -> bool:
        """Return whether this element matches ``selector``.

        The element is the scoping root: ``:scope`` and a top-level ``&``
        match it.
        """
        return selectors.compile(selector).matches(
            self, scope=self, quirks=(self._document_mode() == "quirks")
        )

    @property
    def inner_html(self) -> str:
        """The HTML serialization of this element's children."""
        from .serialize import serialize_children

        return serialize_children(self)

    @inner_html.setter
    def inner_html(self, html: str) -> None:
        """Replace this element's children with the fragment parsed from ``html``.

        The element itself is the parsing context, so e.g. setting it on a
        ``<ul>`` parses list items as a ``<ul>`` fragment would. On a
        ``template`` this replaces the children of its template contents.
        """
        from .html.treebuilder import parse_fragment

        fragment = parse_fragment(html, context=self)
        target = self.content if isinstance(self, TemplateElement) else self
        target._replace_all(fragment)

    @property
    def outer_html(self) -> str:
        """The HTML serialization of this element, including its tags."""
        from .serialize import serialize_element

        return serialize_element(self)

    def _shallow_clone(self):
        clone = _create_element(
            self.local_name, self._attributes, namespace_uri=self.namespace_uri
        )
        clone._copy_attribute_namespaces(self)
        return clone

    def _copy_attribute_namespaces(self, source):
        """Copy ``source``'s attribute namespaces, if it has any."""
        if source._attribute_namespaces is not None:
            self._attribute_namespaces = dict(source._attribute_namespaces)


def _pseudo_class_state(self: Element, name: str) -> bool | None:
    """The state hook of ADR 0014, for the states ``dom`` records.

    ``focus``, ``focus-visible``, ``focus-within`` and ``target`` come from the
    document's record (``set_focused_element``, ``set_target_element``);
    ``None`` for every other name, and while nothing has been recorded.
    """
    if name not in _RECORDED_STATES:
        return None
    root: Node = self
    while root.parent is not None:
        root = root.parent
    if not isinstance(root, Document):
        return None
    if name == "target":
        return None if root._target is None else root._target is self
    focused = root._focus
    if focused is None:
        return None
    if name == "focus-within":
        node: Node | None = focused
        while node is not None:
            if node is self:
                return True
            node = node.parent
        return False
    if focused is not self:
        return False
    return name == "focus" or root._focus_visible


def _install_state_hook() -> None:
    """Give elements ``pseudo_class_state``, when first there is state to tell.

    A resolver matches every interaction-state rule of a sheet against each
    element that has the hook, so elements do without it until a front end
    records focus or a target.
    """
    Element.pseudo_class_state = _pseudo_class_state  # type: ignore[attr-defined]


class _ControlState:
    """What a form control holds beyond its attributes (HTML §4.10).

    ``None`` means "as the attributes say". ``parser_form`` is the form element
    pointer the tree builder associated the control with.
    """

    __slots__ = (
        "checked",
        "dirty_checked",
        "parser_form",
        "selected",
        "selected_dirty",
        "value",
    )

    def __init__(self) -> None:
        self.value: str | None = None
        self.checked: bool | None = None
        self.dirty_checked = False
        self.selected: bool | None = None
        self.selected_dirty = False
        self.parser_form: Element | None = None


class ControlElement(Element):
    """An HTML ``button``, ``input``, ``option``, ``select`` or ``textarea``.

    Its only extra slot holds the state created on first use, so a document
    without forms pays nothing. ``fastenough.dom.forms`` reads and writes it.
    """

    __slots__ = ("_control",)

    def __init__(
        self, local_name: str, attributes: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(local_name, attributes)
        self._control: _ControlState | None = None

    def __repr__(self) -> str:
        return f"<ControlElement {self.local_name}>"

    def _require_control(self) -> _ControlState:
        state = self._control
        if state is None:
            state = self._control = _ControlState()
        return state

    def control_value(self) -> str | None:
        """The value once it is dirty, else ``None`` (the attributes apply)."""
        state = self._control
        return None if state is None else state.value

    def control_checked(self) -> bool | None:
        """Live checkedness (``input``) or selectedness (``option``), or ``None``."""
        state = self._control
        if state is None:
            return None
        return state.selected if self.local_name == "option" else state.checked

    def set_attribute(self, name: str, value: str) -> None:
        super().set_attribute(name, value)
        if self._control is not None:
            self._attribute_changed(name.lower())

    def remove_attribute(self, name: str) -> None:
        super().remove_attribute(name)
        if self._control is not None:
            self._attribute_changed(name.lower())

    def _attribute_changed(self, name: str) -> None:
        state = self._control
        if state is None:
            return
        if name == "checked" and not state.dirty_checked:
            state.checked = None
        elif name == "selected" and not state.selected_dirty:
            state.selected = None

    def _shallow_clone(self) -> ControlElement:
        clone = ControlElement(self.local_name, self._attributes)
        clone._copy_attribute_namespaces(self)
        state = self._control
        if state is not None and self.local_name in ("input", "textarea"):
            copy = clone._require_control()
            copy.value = state.value
            copy.checked = state.checked
            copy.dirty_checked = state.dirty_checked
        return clone


class TemplateElement(Element):
    """A ``<template>`` element.

    The parsed contents of a template are not its children: they live in
    ``content``, a ``DocumentFragment``. ``child_nodes``, ``children``,
    ``text_content`` and the query methods therefore stay empty, as in a
    browser. The spec gives template contents an inert associated document;
    this tree has no node document concept, so ``content`` has no document.
    """

    __slots__ = ("content",)

    def __init__(
        self, local_name: str = "template", attributes: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(local_name, attributes)
        self.content: DocumentFragment = DocumentFragment()

    def __repr__(self) -> str:
        return f"<TemplateElement {self.local_name}>"

    def clone(self, deep: bool = False) -> Self:
        """Clone the element; a deep clone also clones the template contents."""
        clone = super().clone(deep)
        if deep:
            for child in self.content.child_nodes:
                clone.content.append(child.clone(deep=True))
        return clone

    def _shallow_clone(self):
        clone = TemplateElement(self.local_name, self._attributes)
        clone._copy_attribute_namespaces(self)
        return clone


def _index_of(siblings, node):
    """The position of ``node``, trying its hint and the ends first."""
    index = node._index
    if index < len(siblings) and siblings[index] is node:
        return index
    if siblings and siblings[-1] is node:
        return len(siblings) - 1
    index = siblings.index(node)
    node._index = index
    return index


_CONTROL_NAMES = frozenset({"button", "input", "option", "select", "textarea"})


def _create_element(local_name, attributes=None, namespace_uri=HTML_NAMESPACE):
    """Create an element, using the subclass for a template or a form control."""
    if namespace_uri == HTML_NAMESPACE:
        lowered = local_name.lower()
        if lowered == "template":
            return TemplateElement(local_name, attributes)
        if lowered in _CONTROL_NAMES:
            return ControlElement(local_name, attributes)
    return Element(local_name, attributes, namespace_uri)


def _check_element_name(name, label):
    """Check a name passed to ``create_element`` or ``create_element_ns``."""
    if not isinstance(name, str):
        raise TypeError(f"{label} must be a string")
    if not name or any(char in _WHITESPACE for char in name):
        raise ValueError(f"invalid {label} {name!r}")


class DocumentFragment(ParentNode):
    """A lightweight container for a group of nodes.

    A DocumentFragment is never part of the tree: inserting one inserts its
    children, in order, and leaves it empty.
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "<DocumentFragment>"

    @property
    def inner_html(self) -> str:
        """The HTML serialization of this fragment's children."""
        from .serialize import serialize_children

        return serialize_children(self)


class DocumentType(Node):
    """A ``<!DOCTYPE>`` node.

    ``public_id`` and ``system_id`` are empty strings when the DOCTYPE has no
    such identifier, as in the DOM Standard.
    """

    __slots__ = ("name", "public_id", "system_id")

    def __init__(self, name: str, public_id: str = "", system_id: str = "") -> None:
        super().__init__()
        self.name: str = name
        self.public_id: str = public_id
        self.system_id: str = system_id

    def __repr__(self) -> str:
        return f"<DocumentType {self.name}>"

    def _shallow_clone(self):
        return DocumentType(self.name, self.public_id, self.system_id)


class CharacterData(Node):
    """Base class of nodes holding text.

    Offsets and counts are in Python code points, not the UTF-16 code units a
    script would use.
    """

    __slots__ = ("_data",)

    def __init__(self, data: str) -> None:
        super().__init__()
        self._data: str = data

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self._data!r}>"

    @property
    def data(self) -> str:
        return self._data

    @data.setter
    def data(self, value: str | None) -> None:
        self.replace_data(0, len(self._data), "" if value is None else value)

    @property
    def length(self) -> int:
        return len(self._data)

    @property
    def text_content(self) -> str:
        return self._data

    @text_content.setter
    def text_content(self, value: str | None) -> None:
        self.data = value

    def substring_data(self, offset: int, count: int) -> str:
        """``count`` characters from ``offset``; a negative count means all."""
        self._check_offset(offset)
        if count < 0:
            return self._data[offset:]
        return self._data[offset : offset + count]

    def append_data(self, data: str) -> None:
        self.replace_data(len(self._data), 0, data)

    def insert_data(self, offset: int, data: str) -> None:
        self.replace_data(offset, 0, data)

    def delete_data(self, offset: int, count: int) -> None:
        self.replace_data(offset, count, "")

    def replace_data(self, offset: int, count: int, data: str) -> None:
        """Replace ``count`` characters from ``offset`` with ``data``.

        Raises ``IndexSizeError`` for an offset outside the data. A count that
        is negative or past the end means the rest of the data.
        """
        self._check_offset(offset)
        old = self._data
        if count < 0 or offset + count > len(old):
            count = len(old) - offset
        new = old[:offset] + str(data) + old[offset + count :]
        self._data = new
        if _OBSERVING:
            queue_record("characterData", self, old_value=old)

    def _check_offset(self, offset):
        if not 0 <= offset <= len(self._data):
            raise IndexSizeError(f"offset {offset} is outside the data")

    def _shallow_clone(self):
        return type(self)(self._data)


class Text(CharacterData):
    __slots__ = ()

    def split_text(self, offset: int) -> Text:
        """Split at ``offset``, returning the new node holding the rest.

        It is inserted after this node if this node has a parent.
        """
        self._check_offset(offset)
        rest = Text(self._data[offset:])
        parent = self.parent
        if parent is not None:
            parent._insert(rest, self.next_sibling)
        self.replace_data(offset, len(self._data) - offset, "")
        return rest


class Comment(CharacterData):
    __slots__ = ()


_EVENT_INTERFACES: dict[str, type[Event]] = {
    "customevent": CustomEvent,
    "event": Event,
    "events": Event,
    "htmlevents": Event,
    "mouseevent": MouseEvent,
    "mouseevents": MouseEvent,
    "svgevents": Event,
}
