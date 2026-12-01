"""Namespace URIs from Infra, https://infra.spec.whatwg.org/#namespaces.

HTML elements are in the HTML namespace. Foreign content (SVG and MathML)
uses the other element namespaces. The attribute namespaces are for
qualified names such as ``xlink:href``, ``xml:lang`` and ``xmlns:xlink``.
"""

HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"
XML_NAMESPACE = "http://www.w3.org/XML/1998/namespace"
XMLNS_NAMESPACE = "http://www.w3.org/2000/xmlns/"

__all__ = [
    "HTML_NAMESPACE",
    "MATHML_NAMESPACE",
    "SVG_NAMESPACE",
    "XLINK_NAMESPACE",
    "XMLNS_NAMESPACE",
    "XML_NAMESPACE",
]
