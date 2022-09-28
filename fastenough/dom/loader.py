from io import StringIO, BytesIO

from lxml import etree

from .element import DOMElement


class DOMLoader():
    parser = etree.HTMLParser()
    tree = None

    def from_string(self, html):
        self.tree = etree.parse(StringIO(html), self.parser)
        return DOMElement(self.tree)
