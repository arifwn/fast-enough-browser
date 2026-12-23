"""Script preparation and the protocol of the host that runs scripts.

HTML Standard "prepare the script element", as far as a parser-inserted script
needs it. :class:`~fastenough.dom.html.parser.Parser` calls it and then talks to
the :class:`ScriptHost`. See ADR 0033.
"""

from __future__ import annotations

from typing import Protocol

from fastenough.utils.encoding import get_encoding
from fastenough.utils.url import resolve_url

from ..errors import InvalidStateError
from ..nodes import Document, Element

_WHITESPACE = "\t\n\f\r "

# The JavaScript MIME type essences of the MIME Sniffing Standard.
_JAVASCRIPT_TYPES = frozenset(
    {
        "application/ecmascript",
        "application/javascript",
        "application/x-ecmascript",
        "application/x-javascript",
        "text/ecmascript",
        "text/javascript",
        "text/javascript1.0",
        "text/javascript1.1",
        "text/javascript1.2",
        "text/javascript1.3",
        "text/javascript1.4",
        "text/javascript1.5",
        "text/jscript",
        "text/livescript",
        "text/x-ecmascript",
        "text/x-javascript",
    }
)


class Script:
    """A script the parser has prepared, as the host sees it.

    ``type`` is ``"classic"``, ``"module"``, ``"importmap"`` or
    ``"speculationrules"``. ``mode`` says when it runs: ``"immediate"`` (now,
    as an inline classic script), ``"blocking"`` (the parser waits for it),
    ``"defer"`` (after the document is parsed, in order) or ``"async"``
    (as soon as it is ready). ``url`` is the ``src`` resolved against the
    document base URL, or ``None`` for an inline script, whose ``text`` is its
    source. ``has_async``, ``has_defer`` and ``nomodule`` tell which attributes
    the element has (a classic script with ``nomodule`` is never prepared),
    ``charset`` is the encoding an external script is to be decoded with and
    ``parser_inserted`` is always true here.

    ``result`` is what :meth:`ready` was given, the ``text`` of an inline
    script that needs no loading, and ``None`` after :meth:`fail`.
    """

    __slots__ = (
        "_done",
        "_parser",
        "charset",
        "element",
        "failed",
        "has_async",
        "has_defer",
        "mode",
        "nomodule",
        "parser_inserted",
        "result",
        "text",
        "type",
        "url",
    )

    def __init__(
        self,
        element: Element,
        type: str,
        mode: str,
        url: str | None,
        text: str,
        charset: str,
    ) -> None:
        self.element = element
        self.type = type
        self.mode = mode
        self.url = url
        self.text = text
        self.charset = charset
        self.has_async = element.has_attribute("async")
        self.has_defer = element.has_attribute("defer")
        self.nomodule = element.has_attribute("nomodule")
        self.parser_inserted = True
        self.failed = False
        self.result: object = text if url is None else None
        # An inline classic script or import map is ready; others are loaded.
        self._done = mode == "immediate"
        self._parser = None

    @property
    def external(self) -> bool:
        """Whether the script comes from ``url`` rather than the element."""
        return self.url is not None

    @property
    def is_ready(self) -> bool:
        """Whether the host has said the script is loaded (or failed)."""
        return self._done

    def ready(self, result: object = None) -> None:
        """Mark the script as loaded, with what the host needs to run it.

        For an external script or a module the host calls this from
        :meth:`ScriptHost.fetch` or later. An inline module's graph is ready
        when its imports are. ``result`` replaces :attr:`result` unless it is
        ``None``.
        """
        self._finish(result, failed=False)

    def fail(self) -> None:
        """Mark the script as impossible to load: ``error`` is fired at it."""
        self._finish(None, failed=True)

    def _finish(self, result: object, *, failed: bool) -> None:
        if self._done:
            raise InvalidStateError("the script is already ready")
        self._done = True
        self.failed = failed
        if failed:
            self.result = None
        elif result is not None:
            self.result = result
        if self._parser is not None:
            self._parser._script_ready(self)

    def __repr__(self) -> str:
        where = self.url if self.url is not None else "inline"
        return f"<Script {self.type} {self.mode} {where}>"


class ScriptHost(Protocol):
    """What runs the scripts of a parsed document.

    The parser calls both methods from inside ``feed``, ``close``,
    ``Script.ready`` or ``Script.fail``, on the same thread.
    """

    def fetch(self, script: Script) -> None:
        """Start loading a script that is not ready, one with a ``url`` or a module.

        Call ``script.ready(...)`` or ``script.fail()``, now or later.
        """

    def execute(self, script: Script) -> None:
        """Run a script that is ready.

        ``document.write`` may be called here. An exception is reported as a
        script error and the parser goes on.
        """


def is_connected(node: Element) -> bool:
    """Whether ``node`` is in a document tree."""
    parent = node.parent
    while parent is not None:
        if isinstance(parent, Document):
            return True
        parent = parent.parent
    return False


def script_type(element: Element) -> str | None:
    """The type of the ``<script>`` element, or ``None`` if it is not a script."""
    type_attribute = element.get_attribute("type")
    language = element.get_attribute("language")
    if type_attribute == "" or (
        type_attribute is None and (language is None or language == "")
    ):
        type_string = "text/javascript"
    elif type_attribute is not None:
        type_string = type_attribute
    else:
        type_string = f"text/{language}"
    lowered = type_string.lower() if type_string.isascii() else ""
    if lowered in _JAVASCRIPT_TYPES or (
        type_attribute is not None and lowered.strip(_WHITESPACE) in _JAVASCRIPT_TYPES
    ):
        return "classic"
    if lowered in ("module", "importmap", "speculationrules"):
        return lowered
    return None


def prepare(
    element: Element, base_url: str | None, charset: str
) -> Script | str | None:
    """Prepare a parser-inserted ``<script>`` element whose end tag was parsed.

    Returns a :class:`Script`, ``"error"`` when an ``error`` event is to be
    fired at the element, or ``None`` when nothing happens: the element is not
    a script, is empty, is not connected or is disabled.
    """
    source = element.child_text_content
    src = element.get_attribute("src")
    if src is None and not source:
        return None
    if not is_connected(element):
        return None
    kind = script_type(element)
    if kind is None:
        return None
    if kind == "classic":
        if element.has_attribute("nomodule"):
            return None
        event = element.get_attribute("event")
        target = element.get_attribute("for")
        if event is not None and target is not None:
            if target.strip(_WHITESPACE).lower() != "window":
                return None
            if event.strip(_WHITESPACE).lower() not in ("onload", "onload()"):
                return None
    encoding = element.get_attribute("charset")
    charset = (encoding is not None and get_encoding(encoding)) or charset
    url = None
    if src is not None:
        if kind in ("importmap", "speculationrules"):
            return "error"
        src = src.strip(_WHITESPACE).replace("\t", "").replace("\n", "")
        if not src:
            return "error"
        try:
            url = resolve_url(base_url, src)
        except ValueError:
            return "error"
    deferrable = url is not None or kind == "module"
    if not deferrable:
        mode = "immediate"
    elif element.has_attribute("async"):
        mode = "async"
    elif element.has_attribute("defer") or kind == "module":
        mode = "defer"
    else:
        mode = "blocking"
    return Script(element, kind, mode, url, source, charset)
