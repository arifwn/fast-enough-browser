"""The DOM node tree: Document, DocumentType, Element, Text and Comment.

Each node is a single Python object, so querying the same element twice returns the
same object. Elements implement the element protocol used by
``fastenough.css.selectors``.
"""

from types import MappingProxyType

from fastenough.css import selectors

from .attributes import ClassList

_WHITESPACE = " \t\n\r\f"


class HierarchyRequestError(ValueError):
    """Raised when a tree operation would produce an invalid tree."""


class Node:
    """Base class of every node in the tree."""

    __slots__ = ("parent",)

    def __init__(self):
        self.parent = None

    @property
    def parent_element(self):
        """The parent if it is an Element, otherwise ``None``."""
        return self.parent if isinstance(self.parent, Element) else None

    @property
    def previous_sibling(self):
        return self._sibling(-1)

    @property
    def next_sibling(self):
        return self._sibling(1)

    @property
    def previous_element_sibling(self):
        node = self.previous_sibling
        while node is not None and not isinstance(node, Element):
            node = node.previous_sibling
        return node

    @property
    def next_element_sibling(self):
        node = self.next_sibling
        while node is not None and not isinstance(node, Element):
            node = node.next_sibling
        return node

    @property
    def text_content(self):
        return None

    def remove(self):
        """Detach this node from its parent. Does nothing if it has none."""
        if self.parent is not None:
            self.parent.child_nodes.remove(self)
            self.parent = None

    def replace_with(self, *nodes):
        """Replace this node with ``nodes``, in order.

        Does nothing when this node has no parent.
        """
        parent = self.parent
        if parent is None:
            return
        reference = self.next_sibling
        while reference is not None and reference in nodes:
            reference = reference.next_sibling
        parent._validate_insertion_set(nodes, removed=self)
        self.remove()
        for node in nodes:
            parent.insert_before(node, reference)

    def clone(self, deep=False):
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
        index = siblings.index(self) + step
        return siblings[index] if 0 <= index < len(siblings) else None


class ParentNode(Node):
    """A node that can have children: Document or Element."""

    __slots__ = ("child_nodes",)

    def __init__(self):
        super().__init__()
        self.child_nodes = []

    @property
    def children(self):
        """Child elements only, in order."""
        return [node for node in self.child_nodes if isinstance(node, Element)]

    def element_children(self):
        return (node for node in self.child_nodes if isinstance(node, Element))

    @property
    def text_content(self):
        """Concatenated data of every descendant Text node."""
        return "".join(
            node.data for node in self.descendants() if isinstance(node, Text)
        )

    def append(self, node):
        """Append ``node`` as the last child, moving it if it already has a parent."""
        return self.insert_before(node, None)

    def insert_before(self, node, reference=None):
        """Insert ``node`` before ``reference``, or append it when ``reference`` is None.

        A node that already has a parent is moved. Raises ``HierarchyRequestError``
        when the insertion would create a cycle, when ``reference`` is not a child
        of this node, or when the result would be an invalid tree.
        """
        if reference is not None and reference not in self.child_nodes:
            raise HierarchyRequestError("reference node is not a child of this node")
        if reference is node:
            return node
        self._validate_insertion(node)
        node.remove()
        if reference is None:
            self.child_nodes.append(node)
        else:
            index = self.child_nodes.index(reference)
            self.child_nodes.insert(index, node)
        node.parent = self
        return node

    def replace_child(self, new, old):
        """Replace the child ``old`` with ``new`` and return ``old``.

        Raises ``HierarchyRequestError`` when ``old`` is not a child of this node
        or when inserting ``new`` would be invalid.
        """
        if old not in self.child_nodes:
            raise HierarchyRequestError("node to replace is not a child of this node")
        if new is old:
            return old
        self._validate_insertion(new, removed=old)
        reference = old.next_sibling
        if reference is new:
            reference = new.next_sibling
        old.remove()
        self.insert_before(new, reference)
        return old

    def descendants(self):
        """Yield every descendant node in document order (not this node)."""
        stack = list(reversed(self.child_nodes))
        while stack:
            node = stack.pop()
            yield node
            if isinstance(node, ParentNode):
                stack.extend(reversed(node.child_nodes))

    def query_selector(self, selector):
        """Return the first descendant element matching ``selector``, or ``None``.

        Raises ``fastenough.css.selectors.SelectorError`` for an invalid selector.
        """
        return next(selectors.compile(selector).select(self), None)

    def query_selector_all(self, selector):
        """Return every descendant element matching ``selector``, in document order."""
        return list(selectors.compile(selector).select(self))

    def _validate_insertion(self, node, removed=None):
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
        if isinstance(self, Document):
            if isinstance(node, Element) and _has_other(
                self.child_nodes, Element, (node, removed)
            ):
                raise HierarchyRequestError(
                    "a Document can have only one element child"
                )
            if isinstance(node, DocumentType) and _has_other(
                self.child_nodes, DocumentType, (node, removed)
            ):
                raise HierarchyRequestError(
                    "a Document can have only one doctype child"
                )

    def _validate_insertion_set(self, nodes, removed):
        """Validate inserting several nodes at once, before mutating the tree."""
        for node in nodes:
            self._validate_insertion(node, removed)
        if not isinstance(self, Document):
            return
        children = [child for child in self.child_nodes if child is not removed]
        for node in nodes:
            if all(node is not child for child in children):
                children.append(node)
        if sum(isinstance(child, Element) for child in children) > 1:
            raise HierarchyRequestError("a Document can have only one element child")
        if sum(isinstance(child, DocumentType) for child in children) > 1:
            raise HierarchyRequestError("a Document can have only one doctype child")


class Document(ParentNode):
    """The root of a parsed HTML document."""

    __slots__ = ()

    def __repr__(self):
        return "<Document>"

    def create_element(self, name):
        """Create a detached element with a lowercase name."""
        if not isinstance(name, str):
            raise TypeError("element name must be a string")
        if not name or any(char in _WHITESPACE for char in name):
            raise ValueError(f"invalid element name {name!r}")
        return Element(name)

    def create_text_node(self, data):
        """Create a detached Text node."""
        return Text(str(data))

    def create_comment(self, data):
        """Create a detached Comment node."""
        return Comment(str(data))

    @property
    def doctype(self):
        return next(
            (node for node in self.child_nodes if isinstance(node, DocumentType)), None
        )

    @property
    def document_element(self):
        """The root element (``<html>``), or ``None``."""
        return next(self.element_children(), None)

    @property
    def head(self):
        return self._html_child("head")

    @property
    def body(self):
        return self._html_child("body")

    def _html_child(self, name):
        root = self.document_element
        if root is None:
            return None
        return next(
            (el for el in root.element_children() if el.local_name == name), None
        )


class Element(ParentNode):
    """An HTML element."""

    __slots__ = ("_attributes", "_class_list", "computed_style", "local_name")

    def __init__(self, local_name, attributes=None):
        super().__init__()
        self.local_name = local_name.lower()
        self._attributes = {
            name.lower(): value for name, value in (attributes or {}).items()
        }
        self._class_list = ClassList(self)
        self.computed_style = {}

    def __repr__(self):
        return f"<Element {self.local_name}>"

    @property
    def tag_name(self):
        """The lowercase tag name, e.g. ``"p"``."""
        return self.local_name

    @property
    def attributes(self):
        """Read-only mapping of attribute names to values, in source order."""
        return MappingProxyType(self._attributes)

    def get_attribute(self, name):
        return self._attributes.get(name.lower())

    def set_attribute(self, name, value):
        self._attributes[name.lower()] = str(value)

    def has_attribute(self, name):
        return name.lower() in self._attributes

    def remove_attribute(self, name):
        self._attributes.pop(name.lower(), None)

    @property
    def id(self):
        return self._attributes.get("id", "")

    @property
    def class_list(self):
        """A live, set-like view of the ``class`` attribute."""
        return self._class_list

    def matches(self, selector):
        """Return whether this element matches ``selector``."""
        return selectors.compile(selector).matches(self)

    def _shallow_clone(self):
        return Element(self.local_name, self._attributes)


class DocumentType(Node):
    """A ``<!DOCTYPE>`` node."""

    __slots__ = ("name",)

    def __init__(self, name):
        super().__init__()
        self.name = name

    def __repr__(self):
        return f"<DocumentType {self.name}>"

    def _shallow_clone(self):
        return DocumentType(self.name)


class CharacterData(Node):
    """Base class of nodes holding text."""

    __slots__ = ("data",)

    def __init__(self, data):
        super().__init__()
        self.data = data

    def __repr__(self):
        return f"<{type(self).__name__} {self.data!r}>"

    @property
    def text_content(self):
        return self.data

    def _shallow_clone(self):
        return type(self)(self.data)


class Text(CharacterData):
    __slots__ = ()


class Comment(CharacterData):
    __slots__ = ()


def _has_other(nodes, node_type, excluded):
    """Whether ``nodes`` holds a ``node_type`` that is not in ``excluded``."""
    return any(
        isinstance(node, node_type) and all(node is not item for item in excluded)
        for node in nodes
    )
