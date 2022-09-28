
from lxml.cssselect import CSSSelector

class DOMElement():
    id = None
    tree = None
    computed_style = {}

    def __init__(self, tree) -> None:
        self.tree = tree

    def queryselector(self, selector):
        sel = CSSSelector(selector)
        tree = sel(self.tree)
        if len(tree) > 0:
            return DOMElement(tree[0])

    def queryselectorall(self, selector):
        sel = CSSSelector(selector)
        trees = sel(self.tree)
        return [DOMElement(tree) for tree in trees]

    @property
    def children(self):
        return []

    @property
    def text(self):
        pass

    @property
    def attributes(self):
        return []

    @property
    def class_list(self):
        return []

    