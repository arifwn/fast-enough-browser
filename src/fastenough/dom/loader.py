from .parser import parse


class DOMLoader:
    """Parse HTML into a ``Document``."""

    def from_string(self, html):
        return parse(html)
