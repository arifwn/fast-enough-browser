from io import StringIO

from lxml import etree

from .element import DOMElement


class DOMLoader:
    """Parse HTML into a ``DOMElement`` tree."""

    def __init__(self):
        # lxml parsers are not thread-safe, so each loader gets its own.
        self.parser = etree.HTMLParser()
        self.tree = None

    def from_string(self, html):
        self.tree = etree.parse(StringIO(html), self.parser)
        return DOMElement(self.tree)
