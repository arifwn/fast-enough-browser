"""The DOM node tree: Document, DocumentType, Element, Text and Comment.

Each node is a single Python object, so querying the same element twice returns the
same object. Elements implement the element protocol used by
``fastenough.css.selectors``.
"""

from types import MappingProxyType

from fastenough.css import selectors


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
        if isinstance(node, Document):
            raise TypeError("a Document cannot be a child node")
        ancestor = self
        while ancestor is not None:
            if ancestor is node:
                raise ValueError("cannot append a node to itself or its descendant")
            ancestor = ancestor.parent
        node.remove()
        node.parent = self
        self.child_nodes.append(node)
        return node

    def descendants(self):
        """Yield every descendant node in document order (not this node)."""
        stack = list(reversed(self.child_nodes))
        while stack:
            node = stack.pop()
            yield node
            if isinstance(node, ParentNode):
                stack.extend(reversed(node.child_nodes))

    def queryselector(self, selector):
        """Return the first descendant element matching ``selector``, or ``None``.

        Raises ``fastenough.css.selectors.SelectorError`` for an invalid selector.
        """
        return next(selectors.compile(selector).select(self), None)

    def queryselectorall(self, selector):
        """Return every descendant element matching ``selector``, in document order."""
        return list(selectors.compile(selector).select(self))


class Document(ParentNode):
    """The root of a parsed HTML document."""

    __slots__ = ()

    def __repr__(self):
        return "<Document>"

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

    __slots__ = ("_attributes", "computed_style", "local_name")

    def __init__(self, local_name, attributes=None):
        super().__init__()
        self.local_name = local_name.lower()
        self._attributes = {
            name.lower(): value for name, value in (attributes or {}).items()
        }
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
        """The class names, split on ASCII whitespace."""
        return selectors.split_ascii_whitespace(self._attributes.get("class", ""))

    def matches(self, selector):
        """Return whether this element matches ``selector``."""
        return selectors.compile(selector).matches(self)


class DocumentType(Node):
    """A ``<!DOCTYPE>`` node."""

    __slots__ = ("name",)

    def __init__(self, name):
        super().__init__()
        self.name = name

    def __repr__(self):
        return f"<DocumentType {self.name}>"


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


class Text(CharacterData):
    __slots__ = ()


class Comment(CharacterData):
    __slots__ = ()
