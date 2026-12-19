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
from .namespaces import HTML_NAMESPACE

_WHITESPACE = " \t\n\r\f"


class HierarchyRequestError(ValueError):
    """Raised when a tree operation would produce an invalid tree."""


class Node:
    """Base class of every node in the tree."""

    __slots__ = ("_index", "parent")

    def __init__(self) -> None:
        self.parent: ParentNode | None = None
        # A hint for _sibling: this node's position in its parent's child_nodes,
        # or stale. 0 is correct for a first child and merely stale otherwise.
        self._index: int = 0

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

    def remove(self) -> None:
        """Detach this node from its parent. Does nothing if it has none."""
        if self.parent is not None:
            self.parent.child_nodes.remove(self)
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
        self.remove()
        parent._insert_nodes(nodes, reference)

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
        """Concatenated data of every descendant Text node."""
        return "".join(
            node.data for node in self.descendants() if isinstance(node, Text)
        )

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
            return node
        self._validate_insertion(node, reference=reference)
        self._insert_nodes((node,), reference)
        return node

    def replace_child(self, new: Node, old: Node) -> Node:
        """Replace the child ``old`` with ``new`` and return ``old``.

        Raises ``HierarchyRequestError`` when ``old`` is not a child of this node
        or when inserting ``new`` would be invalid.
        """
        if old not in self.child_nodes:
            raise HierarchyRequestError("node to replace is not a child of this node")
        if new is old:
            return old
        self._validate_insertion(new, reference=old, removed=old)
        reference = old.next_sibling
        if reference is new:
            reference = new.next_sibling
        old.remove()
        self._insert_nodes((new,), reference)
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

    def _insert_node(self, node, reference):
        """Insert a single node without validating it."""
        node.remove()
        if reference is None:
            self.child_nodes.append(node)
        else:
            self.child_nodes.insert(self.child_nodes.index(reference), node)
        node.parent = self
        return node

    def _insert_nodes(self, nodes, reference):
        """Insert nodes without validating them, expanding DocumentFragments."""
        for node in nodes:
            if isinstance(node, DocumentFragment):
                for child in list(node.child_nodes):
                    self._insert_node(child, reference)
            else:
                self._insert_node(node, reference)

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


class Document(ParentNode):
    """The root of a parsed HTML document."""

    __slots__ = ("character_set", "mode")

    def __init__(self) -> None:
        super().__init__()
        # "no-quirks", "quirks" or "limited-quirks", set from the DOCTYPE by the
        # tree builder's "initial" insertion mode.
        self.mode: str = "no-quirks"
        self.character_set: str = "UTF-8"

    def __repr__(self) -> str:
        return "<Document>"

    def _shallow_clone(self):
        clone = Document()
        clone.mode = self.mode
        clone.character_set = self.character_set
        return clone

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
        self._attributes[name] = str(value)
        if self._attribute_namespaces is not None:
            # The non-namespaced setter replaces the attribute, whatever
            # namespace it used to have.
            self._attribute_namespaces.pop(name, None)

    def has_attribute(self, name: str) -> bool:
        if self.namespace_uri == HTML_NAMESPACE:
            name = name.lower()
        return name in self._attributes

    def remove_attribute(self, name: str) -> None:
        if self.namespace_uri == HTML_NAMESPACE:
            name = name.lower()
        self._attributes.pop(name, None)
        if self._attribute_namespaces is not None:
            self._attribute_namespaces.pop(name, None)

    def set_attribute_ns(
        self, namespace_uri: str | None, qualified_name: str, value: str
    ) -> None:
        """Set ``qualified_name`` in ``namespace_uri`` to ``value``.

        Unlike ``set_attribute``, the name is never lowercased: the method
        follows the DOM's ``setAttributeNS``. A falsy namespace removes any
        namespace recorded for the name.
        """
        self._attributes[qualified_name] = str(value)
        if namespace_uri:
            if self._attribute_namespaces is None:
                self._attribute_namespaces = {}
            self._attribute_namespaces[qualified_name] = namespace_uri
        elif self._attribute_namespaces is not None:
            self._attribute_namespaces.pop(qualified_name, None)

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
        for child in list(target.child_nodes):
            child.remove()
        for child in list(fragment.child_nodes):
            target.append(child)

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


def _create_element(local_name, attributes=None, namespace_uri=HTML_NAMESPACE):
    """Create an element, using the template subclass for an HTML template."""
    if namespace_uri == HTML_NAMESPACE and local_name.lower() == "template":
        return TemplateElement(local_name, attributes)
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
    """Base class of nodes holding text."""

    __slots__ = ("data",)

    def __init__(self, data: str) -> None:
        super().__init__()
        self.data: str = data

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.data!r}>"

    @property
    def text_content(self) -> str:
        return self.data

    def _shallow_clone(self):
        return type(self)(self.data)


class Text(CharacterData):
    __slots__ = ()


class Comment(CharacterData):
    __slots__ = ()
