"""What saving a page with its files needs of the engine (ADR 0049).

The engine writes the document and its style sheets as text with every
reference that is to become a saved file left out, and says where each goes
and which URL it is. The browser process fetches the files, names them and
puts the names in; the engine never learns them and writes nothing. A
reference that is not saved is written here as an absolute URL.

The rules follow Chrome 158's "Webpage, Complete" where that gives a copy
that works.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urldefrag, urlsplit, urlunsplit

from fastenough import dom
from fastenough.css.media import MediaContext
from fastenough.css.stylesheet import decode_stylesheet
from fastenough.dom import forms
from fastenough.dom.elements import RAW_TEXT_ELEMENTS
from fastenough.dom.serialize import SERIALIZES_AS_VOID, _escape
from fastenough.renderer import BUILTIN_DECODERS
from fastenough.renderer._sources import ImageSources
from fastenough.utils.progress import ProgressCancelled
from fastenough.utils.url import resolve_url

__all__ = [
    "MAX_REFERENCES",
    "MAX_RESOURCES",
    "MAX_SHEETS",
    "MAX_TEXT",
    "describe",
]

#: Past these, references stay links to where they were.
MAX_REFERENCES = 20_000
MAX_RESOURCES = 2_000
MAX_SHEETS = 256
MAX_TEXT = 32 * 1024 * 1024  # characters of all style sheets

_HTML = "http://www.w3.org/1999/xhtml"
_SVG = "http://www.w3.org/2000/svg"
_SPACE = "\t\n\f\r "
_SAVED_SCHEMES = ("http", "https", "file")
_URL_SAFE = ":/?#[]@!$&*+,;=%"
_BACKGROUND = frozenset({"body", "table", "thead", "tbody", "tfoot", "tr", "td", "th"})
# Attributes that only link: written as absolute URLs.
_LINKS = {
    "a": ("href",),
    "area": ("href",),
    "audio": ("src",),
    "embed": ("src",),
    "form": ("action",),
    "button": ("formaction",),
    "input": ("formaction",),
    "iframe": ("src",),
    "frame": ("src",),
    "video": ("src", "poster"),
    "source": ("src",),
    "track": ("src",),
}
_SVG_LINKS = frozenset({"a", "image", "use", "script", "feImage"})

# One token of CSS, enough to find its URLs without changing anything else.
_CSS = re.compile(
    r"""
    (?P<comment>/\*.*?(?:\*/|\Z))
  | (?P<string>"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?)
  | (?P<at>@(?:[-\w]|\\[^\n])+)
  | (?P<name>(?:[-\w]|\\(?:[0-9a-fA-F]{1,6}[ \t\n\f\r]?|[^\n]))+(?P<paren>\()?)
  | (?P<space>[ \t\n\f\r]+)
  | (?P<other>.)
    """,
    re.DOTALL | re.VERBOSE,
)
_UNQUOTED = re.compile(
    r"""[ \t\n\f\r]*(?!["'])((?:[^)\\ \t\n\f\r"'(]|\\.)*)[ \t\n\f\r]*(?:\)|\Z)""",
    re.DOTALL,
)
_ESCAPE = re.compile(
    r"\\(?:([0-9a-fA-F]{1,6})[ \t\n\f\r]?|(\r\n|[\n\f\r])|(.))", re.DOTALL
)
_CHARSET = re.compile(r'\A@charset "[^"]*";')


def _unescape(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        if match[1]:
            number = int(match[1], 16)
            if not number or number > 0x10FFFF or 0xD800 <= number < 0xE000:
                return "\ufffd"
            return chr(number)
        return "" if match[2] else match[3]

    return _ESCAPE.sub(one, text)


class _Text:
    """One file being written."""

    def __init__(self) -> None:
        self._chunks: list[str] = []
        self.length = 0
        self.refs: list[list[Any]] = []

    def add(self, text: str) -> None:
        self._chunks.append(text)
        self.length += len(text)

    def data(self) -> dict[str, Any]:
        return {"text": "".join(self._chunks), "refs": self.refs}


class _Describer:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.url: str = session.url
        self.base: str = session.base_url or session.url
        self.files: list[dict[str, Any]] = []
        self.resources: list[dict[str, Any]] = []
        self._numbers: dict[tuple[str, str], int] = {}
        # Sheets still to write: (resource number, URL).
        self._sheets: list[tuple[int, str]] = []
        self._count = 0
        self._text = 0
        types = frozenset(t for d in BUILTIN_DECODERS for t in d.mime_types)
        self.sources = ImageSources(
            MediaContext(width=session._width, height=session._height),
            types | {"image/svg+xml"},
        )

    # URLs

    def resolve(self, href: str, base: str) -> str | None:
        """``href`` as an absolute URL, or ``None`` when it is to stay."""
        href = href.strip(_SPACE)
        if not href or href.lower().startswith(("data:", "javascript:", "blob:")):
            return None
        try:
            return resolve_url(base, href)
        except ValueError:
            return None

    def link(self, out: _Text, url: str, html: bool) -> None:
        """Write an absolute URL that is not saved."""
        url = quote(url, safe=_URL_SAFE, errors="replace")
        out.add(url.replace("&", "&amp;") if html else url)

    def reference(
        self, out: _Text, url: str, kind: str, html: bool, sheet: bool = False
    ) -> None:
        """Write a reference to a file to save, or the URL if it cannot be."""
        bare, fragment = urldefrag(url)
        if urlsplit(bare).scheme.lower() not in _SAVED_SCHEMES:
            self.link(out, url, html)
            return
        number = self._numbers.get((bare, kind))
        if number is None:
            if len(self.resources) >= MAX_RESOURCES:
                self.link(out, url, html)
                return
            number = self._numbers[bare, kind] = len(self.resources)
            self.resources.append({"url": bare, "kind": kind, "file": None})
            if sheet:
                self._sheets.append((number, bare))
        if self._count >= MAX_REFERENCES:
            self.link(out, url, html)
            return
        self._count += 1
        out.refs.append([out.length, number, html, fragment])

    # CSS

    def css(
        self,
        out: _Text,
        text: str,
        base: str,
        *,
        attribute: bool = False,
    ) -> None:
        """Write ``text`` with its URLs rewritten. ``attribute`` says that it
        is the value of an HTML attribute."""

        def plain(piece: str) -> None:
            out.add(_escape(piece, attribute=True) if attribute else piece)

        def emit(value: str, kind: str) -> bool:
            """Write the URL ``value`` in quotes; ``False`` to leave it."""
            if value.strip(_SPACE).startswith("#"):
                return False
            url = self.resolve(value, base)
            if url is None:
                return False
            quoted = "&quot;" if attribute else '"'
            out.add(quoted)
            if kind == "sheet":
                self.reference(out, url, "sheet", attribute, sheet=True)
            elif kind == "image" and self._was_loaded(url):
                self.reference(out, url, "file", attribute)
            else:
                self.link(out, url, attribute)
            out.add(quoted)
            return True

        parens: list[str] = []
        braces: list[bool] = []  # whether each block is an ``@font-face``
        font_next = False
        at = ""  # the at-rule whose URL comes next
        position, length, done = 0, len(text), 0
        while position < length:
            match = _CSS.match(text, position)
            assert match is not None
            position = match.end()
            kind = match.lastgroup
            token = match[0]
            if kind in ("comment", "space"):
                continue
            in_font = bool(braces) and braces[-1]
            if kind == "string":
                if at == "namespace":
                    continue
                name = parens[-1] if parens else ""
                if at == "import" or name in ("url", "src"):
                    wanted = "sheet" if at == "import" else "image"
                elif name in ("image-set", "-webkit-image-set"):
                    wanted = "image"
                else:
                    continue
                at = ""
                body = token[1:-1] if token[-1] == token[0] else token[1:]
                plain(text[done : match.start()])
                if emit(_unescape(body), "font" if in_font else wanted):
                    done = position
                else:
                    done = match.start()
            elif kind == "at":
                at = _unescape(token[1:]).lower()
                font_next = at == "font-face"
                if at not in ("import", "namespace"):
                    at = ""
            elif kind == "name":
                if match["paren"] is None:
                    continue
                name = _unescape(token[:-1]).lower()
                if name == "url":
                    bare = _UNQUOTED.match(text, position)
                    if bare is not None:
                        position = bare.end()
                        if at == "namespace":
                            continue
                        wanted = "sheet" if at == "import" else "image"
                        at = ""
                        plain(text[done : match.start()])
                        out.add("url(")
                        if emit(_unescape(bare[1]), "font" if in_font else wanted):
                            out.add(")")
                            done = position
                        else:
                            plain(bare[0])
                            done = position
                        continue
                parens.append(name)
            elif token == "(":
                parens.append("")
            elif token == ")":
                if parens:
                    parens.pop()
            elif token == "{":
                braces.append(font_next)
                font_next = False
                parens.clear()
            elif token == "}":
                if braces:
                    braces.pop()
                parens.clear()
            elif token == ";":
                at = ""
                parens.clear()
        plain(text[done:])

    def _was_loaded(self, url: str) -> bool:
        """Whether the page was given what ``url`` names."""
        loaded = self.session._loaded
        for name in (url, urldefrag(url).url):
            if name in loaded and not isinstance(loaded[name], Exception):
                return loaded[name] is not None
        return False

    def sheets(self) -> None:
        """Write the sheets named, and those they import."""
        done = 0
        while done < len(self._sheets):
            number, url = self._sheets[done]
            done += 1
            if len(self.files) > MAX_SHEETS or self._text > MAX_TEXT:
                continue
            try:
                text = decode_stylesheet(self.session._load(url))
            except ProgressCancelled:
                raise
            except Exception:  # noqa: BLE001, S112 - it stays a link
                continue
            if text is None:
                continue
            self._text += len(text)
            out = _Text()
            out.add('@charset "UTF-8";')
            self.css(out, _CHARSET.sub("", text.removeprefix("\ufeff")), url)
            self.resources[number]["file"] = len(self.files)
            self.files.append(out.data())

    # The document

    def document(self) -> None:
        out = _Text()
        self.files.append({})  # first, written last
        stack: list[Any] = list(reversed(self.session.document.child_nodes))
        root = self.session.document.document_element
        while stack:
            node = stack.pop()
            if isinstance(node, str):
                out.add(node)
            elif isinstance(node, dom.Element):
                if node is root:
                    out.add(f"\n{self._saved_from()}\n")
                self.element(out, node, stack)
            elif isinstance(node, dom.Text):
                self.text(out, node)
            elif isinstance(node, dom.Comment):
                out.add(f"<!--{node.data}-->")
            elif isinstance(node, dom.DocumentType):
                out.add(_doctype(node))
        self.files[0] = out.data()

    def _saved_from(self) -> str:
        parts = urlsplit(self.url)
        netloc = parts.netloc.rpartition("@")[2]  # no password in the copy
        url = urlunsplit(parts._replace(netloc=netloc))
        url = quote(url, safe=_URL_SAFE, errors="replace").replace("--", "-%2D")
        return f"<!-- saved from url=({len(url):04}){url} -->"

    def text(self, out: _Text, node: Any) -> None:
        parent = node.parent
        data = node.data
        if isinstance(parent, dom.Element):
            name = parent.local_name
            if name == "style" and parent.namespace_uri in (_HTML, _SVG):
                if parent.namespace_uri == _HTML:
                    self.css(out, data, self.base)
                else:
                    self.css(out, data, self.base, attribute=True)
                return
            if parent.namespace_uri == _HTML:
                if name in RAW_TEXT_ELEMENTS:
                    out.add(data)
                    return
                # The parser drops one line feed there, so write it twice.
                if (
                    name in ("pre", "textarea", "listing")
                    and data.startswith("\n")
                    and parent.child_nodes[0] is node
                ):
                    out.add("\n")
        out.add(_escape(data))

    def element(self, out: _Text, element: Any, stack: list[Any]) -> None:
        name = element.local_name
        html = element.namespace_uri == _HTML
        attributes = element.attributes
        if html:
            if name == "picture":
                self.sources.enter_picture(element)
            if name == "source" and _in_picture(element):
                return  # its choice is written on the image
            if name == "meta" and _drops_meta(element):
                return
        # What each rewritten attribute becomes: ``None`` leaves it out.
        changes: dict[str, Any] = {}
        if html:
            self._html_changes(element, name, changes)
        elif element.namespace_uri == _SVG and name in _SVG_LINKS:
            for key in ("href", "xlink:href"):
                value = attributes.get(key)
                if value is not None and not value.startswith("#"):
                    changes[key] = ("link", value)
        out.add(f"<{name}")
        extra = changes.pop("", None)
        for key, value in attributes.items():
            if key == "style":
                out.add(' style="')
                self.css(out, value, self.base, attribute=True)
                out.add('"')
                continue
            if key not in changes:
                out.add(f' {key}="{_escape(value, attribute=True)}"')
                continue
            change = changes.pop(key)
            if change is None:
                continue
            self._attribute(out, key, value, change)
        for key, change in changes.items():
            if change is not None:
                self._attribute(out, key, "", change)
        if extra is not None:
            out.add(extra)
        out.add(">")
        if html and name in SERIALIZES_AS_VOID:
            return
        if html and name == "head":
            out.add(
                '<meta http-equiv="Content-Type" content="text/html; charset=UTF-8">'
            )
        stack.append(f"</{name}>")
        holder = (
            element.content if isinstance(element, dom.TemplateElement) else element
        )
        stack.extend(reversed(holder.child_nodes))

    def _attribute(self, out: _Text, key: str, value: str, change: Any) -> None:
        how, href, *rest = change
        url = self.resolve(href, self.base)
        out.add(f' {key}="')
        if url is None:
            out.add(_escape(href, attribute=True))
        elif how == "link":
            self.link(out, url, True)
        elif how == "sheet":
            self.reference(out, url, "sheet", True, sheet=True)
        else:
            self.reference(out, url, "file", True)
        if rest:  # a ``srcset`` descriptor
            out.add(rest[0])
        out.add('"')

    def _html_changes(self, element: Any, name: str, changes: dict[str, Any]) -> None:
        get = element.get_attribute
        for key in _LINKS.get(name, ()):
            value = get(key)
            if value is None or (value.startswith("#") and self.base == self.url):
                continue
            # An empty one names the document itself.
            changes[key] = ("link", value or self.base)
        if name == "base" and get("href") is not None:
            changes["href"] = None
        elif name == "img":
            self._image_changes(element, changes)
        elif name == "input" and forms.control_type(element) == "image":
            if get("src"):
                changes["src"] = ("file", get("src"))
        elif name == "object" and get("data"):
            image = (get("type") or "").lower().startswith("image/")
            changes["data"] = ("file" if image else "link", get("data"))
        elif name == "script" and get("src"):
            changes["src"] = ("file", get("src"))
            changes["integrity"] = changes["crossorigin"] = None
        elif name == "link" and get("href") is not None:
            rel = (get("rel") or "").lower().split()
            how = "link"
            if "stylesheet" in rel:
                if "alternate" not in rel and not element.has_attribute("disabled"):
                    how = "sheet"
            elif ("preload" in rel and (get("as") or "").lower() != "font") or (
                "modulepreload" in rel
            ):
                how = "file"
            changes["href"] = (how, get("href"))
            if how != "link":
                changes["integrity"] = changes["crossorigin"] = None
        if name in _BACKGROUND and get("background"):
            changes["background"] = ("file", get("background"))

    def _image_changes(self, element: Any, changes: dict[str, Any]) -> None:
        """Only the image shown is saved, so the copy names just that."""
        chosen = self.sources.select(element)
        src = element.get_attribute("src")
        parent = element.parent
        chooses = element.has_attribute("srcset") or (
            isinstance(parent, dom.Element) and parent.local_name == "picture"
        )
        if chosen is None:
            if src:
                changes["src"] = ("file", src)
            return
        url, density = chosen
        changes["src"] = ("file", url)
        if chooses:
            changes["srcset"] = changes["sizes"] = None
            if density != 1 and 0 < density < 1e6:
                changes["srcset"] = ("file", url, f" {density:g}x")


def _in_picture(element: Any) -> bool:
    parent = element.parent
    return isinstance(parent, dom.Element) and parent.local_name == "picture"


def _drops_meta(element: Any) -> bool:
    """The encoding is ours now, and a content security policy written for the
    web would keep the copy from its own files."""
    if element.has_attribute("charset"):
        return True
    equivalent = (element.get_attribute("http-equiv") or "").strip(_SPACE).lower()
    return equivalent in ("content-type", "content-security-policy")


def _doctype(node: Any) -> str:
    def quoted(value: str) -> str:
        return f"'{value}'" if '"' in value else f'"{value}"'

    ids = ""
    if node.public_id:
        ids = f" PUBLIC {quoted(node.public_id)}"
        if node.system_id:
            ids += f" {quoted(node.system_id)}"
    elif node.system_id:
        ids = f" SYSTEM {quoted(node.system_id)}"
    return f"<!DOCTYPE {node.name}{ids}>"


def describe(session: Any) -> dict[str, Any]:
    """``files`` (the document first, then style sheets), each ``text`` and
    ``refs`` of ``(offset, resource, html, fragment)``, and ``resources``,
    each ``url``, ``kind`` (``"file"`` or ``"sheet"``) and ``file``, the number
    of a sheet's text in ``files`` or ``None``."""
    describer = _Describer(session)
    describer.document()
    describer.sheets()
    return {"files": describer.files, "resources": describer.resources}
