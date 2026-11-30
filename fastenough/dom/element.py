from lxml.cssselect import CSSSelector


class DOMElement:
    """Browser-style wrapper around an lxml element or element tree."""

    def __init__(self, tree):
        self.tree = tree
        self.id = None
        self.computed_style = {}

    def queryselector(self, selector):
        """Return the first element matching ``selector``, or ``None``."""
        matches = CSSSelector(selector)(self.tree)
        if matches:
            return DOMElement(matches[0])
        return None

    def queryselectorall(self, selector):
        """Return every element matching ``selector``, in document order."""
        return [DOMElement(match) for match in CSSSelector(selector)(self.tree)]

    @property
    def children(self):
        return []

    @property
    def text(self):
        return None

    @property
    def attributes(self):
        return []

    @property
    def class_list(self):
        return []
