"""Collect a document's own ``<style>`` and ``<link rel=stylesheet>`` sheets.

This module reads the tree exclusively through the document and element
protocol (ADR 0015) and never imports ``fastenough.dom`` (ADR 0003):

- Document root: ``element_children()`` and optional ``character_set``
  (defaults to ``"UTF-8"`` when absent or ``None``).
- Elements: ``local_name``, optional ``namespace_uri`` (absent means HTML),
  ``get_attribute(name)``, ``element_children()``, and optional
  ``child_text_content`` (falling back to ``text_content`` when absent).

Spec sections followed:

- HTML Standard: ``update-a-style-block``, ``link-type-stylesheet``,
  ``processing-the-type-attribute``, ``frozen-base-url``,
  ``attr-meta-http-equiv-default-style``, ``attr-link-disabled``.
- SVG 2 §6.2: ``style`` element defaults ``type`` to ``text/css``.
- CSSOM: ``create a CSS style sheet``, ``add a CSS style sheet``,
  ``preferred CSS style sheet set name``, ``CSS style sheet set``,
  ``enable a CSS style sheet set`` (an untitled ``alternate stylesheet`` is
  disabled, matching Blink/Gecko/WebKit and CSSOM's persistent-sheet
  definition).
- CSS Syntax 3 §3.2: environment encoding for linked stylesheets.

Out of scope: presentational hints, HTTP ``Link`` and ``Default-Style``
headers, ``blocking``/``integrity``/``crossorigin``, shadow roots,
constructable/adopted sheets, live updates after DOM mutations, and
``<noscript>`` with scripting on.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from fastenough.utils.encoding import get_encoding
from fastenough.utils.progress import ProgressEvent, _reporter
from fastenough.utils.url import document_base_url

from ._states import HTML_NAMESPACE, _ascii_lower, element_namespace
from .media import parse_media_query_list
from .protocols import DocumentProtocol, StylesheetLoader
from .stylesheet import (
    MAX_IMPORTS,
    Origin,
    StyleSheet,
    _charge_repeat_budget,
    _load_url,
    _LoadBudget,
    _parse_stylesheet,
    _resolve_url,
)

__all__ = ["document_stylesheets"]

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_ASCII_WHITESPACE = "\t\n\f\r "
_ASCII_WS_RE = re.compile(r"[\t\n\f\r ]+")
_MISSING = object()


def _split_ascii_whitespace(value):
    return [token for token in _ASCII_WS_RE.split(value) if token]


def _enable_style_sheet_set(sheets, name):
    """Enable the named style sheet set and disable all other sets (CSSOM)."""
    for sheet in sheets:
        if sheet.load_error is not None or sheet.title is None:
            continue
        sheet.disabled = True if name == "" else (sheet.title != name)


def _add_sheet(sheets, sheet, preferred_set):
    """Apply CSSOM's 'add a CSS style sheet' disabled/preferred-set rules."""
    if sheet.title is not None and not sheet.alternate and preferred_set == "":
        preferred_set = sheet.title
        _enable_style_sheet_set(sheets, preferred_set)
    if sheet.title is None:
        # Persistent sheets are enabled; untitled alternates stay disabled.
        sheet.disabled = sheet.alternate
    else:
        sheet.disabled = sheet.title != preferred_set
    return preferred_set


def _collect_tree_events(document):
    """Iterative pre-order walk collecting base href, metas, styles and links."""
    base_href = None
    events = []
    stack = list(reversed(list(document.element_children())))
    while stack:
        element = stack.pop()
        children = list(element.element_children())
        if children:
            stack.extend(reversed(children))
        namespace = element_namespace(element)
        local_name = element.local_name
        if namespace == HTML_NAMESPACE:
            if local_name == "base":
                if base_href is None:
                    href = element.get_attribute("href")
                    if href is not None:
                        base_href = href
            elif local_name == "meta":
                http_equiv = element.get_attribute("http-equiv")
                if (
                    http_equiv is not None
                    and _ascii_lower(http_equiv) == "default-style"
                ):
                    content = element.get_attribute("content")
                    if content:
                        events.append(("meta", content))
            elif local_name == "style":
                events.append(("style", element))
            elif local_name == "link":
                events.append(("link", element))
        elif namespace == SVG_NAMESPACE and local_name == "style":
            events.append(("style", element))
    return base_href, events


def _style_element_text(element):
    """Read DOM child text content, falling back to ``text_content`` if absent."""
    text = getattr(element, "child_text_content", _MISSING)
    if text is _MISSING:
        text = getattr(element, "text_content", "")
    return "" if text is None else text


def _failed_link_sheet(element, resolved, title, alternate, media_list, error):
    """Build a disabled placeholder sheet recording a ``<link>`` load failure."""
    return StyleSheet(
        Origin.AUTHOR,
        [],
        url=resolved,
        owner_node=element,
        href=resolved,
        title=title,
        alternate=alternate,
        disabled=True,
        media=media_list,
        load_error=error,
    )


def document_stylesheets(
    document: DocumentProtocol,
    *,
    url: str | None = None,
    loader: StylesheetLoader | None = None,
    style_set: str | None = None,
    progress: Callable[[ProgressEvent], object] | None = None,
) -> list[StyleSheet]:
    """Collect ``document``'s author ``<style>`` and ``<link rel=stylesheet>`` sheets.

    Returns a list of :class:`~fastenough.css.StyleSheet` objects in tree
    order of their owner elements, with ``style_set`` (when given) enabled as
    the active CSS style sheet set.

    ``progress`` is told how far it is (:mod:`fastenough.utils.progress`): a
    ``fetch`` around each call of ``loader`` and ``parse-stylesheet`` for each
    sheet, counted in rules, with no ``resource`` for ``<style>``.
    """
    base_href, events = _collect_tree_events(document)
    doc_base_url = document_base_url(url, base_href)
    raw_charset = getattr(document, "character_set", None)
    doc_encoding = (
        get_encoding(raw_charset) if isinstance(raw_charset, str) else None
    ) or "UTF-8"
    raw_mode = getattr(document, "mode", "no-quirks")
    doc_mode = raw_mode if isinstance(raw_mode, str) else "no-quirks"

    budget = _LoadBudget()
    reporter = _reporter(progress)
    sheets = []
    preferred_set = ""

    for kind, item in events:
        if kind == "meta":
            if item != preferred_set:
                preferred_set = item
                _enable_style_sheet_set(sheets, preferred_set)
            continue

        if kind == "style":
            type_attr = item.get_attribute("type")
            if (
                type_attr is not None
                and type_attr != ""
                and _ascii_lower(type_attr) != "text/css"
            ):
                continue
            title = item.get_attribute("title") or None
            media_list = parse_media_query_list(item.get_attribute("media") or "")
            sheet = _parse_stylesheet(
                _style_element_text(item),
                Origin.AUTHOR,
                base_url=doc_base_url,
                loader=loader,
                environment_encoding=doc_encoding,
                budget=budget,
                reporter=reporter,
                owner_node=item,
                href=None,
                title=title,
                alternate=False,
                disabled=False,
                sheet_media=media_list,
                document_mode=doc_mode,
            )
            sheets.append(sheet)
            preferred_set = _add_sheet(sheets, sheet, preferred_set)
            continue

        rel = item.get_attribute("rel")
        if rel is None:
            continue
        tokens = {_ascii_lower(token) for token in _split_ascii_whitespace(rel)}
        if "stylesheet" not in tokens:
            continue
        href = item.get_attribute("href")
        if not href:
            continue
        type_attr = item.get_attribute("type")
        if type_attr is not None and type_attr != "":
            essence = _ascii_lower(type_attr.partition(";")[0].strip(_ASCII_WHITESPACE))
            if essence != "text/css":
                continue
        if item.get_attribute("disabled") is not None:
            continue

        alternate = "alternate" in tokens
        resolved = _resolve_url(doc_base_url, href)
        title = item.get_attribute("title") or None
        media_list = parse_media_query_list(item.get_attribute("media") or "")
        charset_attr = item.get_attribute("charset")
        env_encoding = (
            get_encoding(charset_attr) if charset_attr is not None else None
        ) or doc_encoding

        if loader is None:
            sheets.append(
                _failed_link_sheet(
                    item,
                    resolved,
                    title,
                    alternate,
                    media_list,
                    RuntimeError("no stylesheet loader provided"),
                )
            )
            continue
        if budget.sheets_parsed >= MAX_IMPORTS:
            sheets.append(
                _failed_link_sheet(
                    item,
                    resolved,
                    title,
                    alternate,
                    media_list,
                    RuntimeError(f"stylesheet parse limit ({MAX_IMPORTS}) exceeded"),
                )
            )
            continue

        text, child_encoding, load_error = _load_url(
            resolved, loader, env_encoding, budget, reporter
        )
        if load_error is not None:
            sheets.append(
                _failed_link_sheet(
                    item, resolved, title, alternate, media_list, load_error
                )
            )
            continue
        if text is None:
            sheets.append(
                _failed_link_sheet(
                    item,
                    resolved,
                    title,
                    alternate,
                    media_list,
                    budget.missing.get(resolved)
                    or LookupError(f"stylesheet loader returned None for {resolved!r}"),
                )
            )
            continue
        if not _charge_repeat_budget(resolved, len(text), budget):
            sheets.append(
                _failed_link_sheet(
                    item,
                    resolved,
                    title,
                    alternate,
                    media_list,
                    RuntimeError("stylesheet repeat budget exceeded"),
                )
            )
            continue

        sheet = _parse_stylesheet(
            text,
            Origin.AUTHOR,
            base_url=resolved,
            loader=loader,
            environment_encoding=child_encoding,
            budget=budget,
            reporter=reporter,
            owner_node=item,
            href=resolved,
            title=title,
            alternate=alternate,
            disabled=False,
            sheet_media=media_list,
            document_mode=doc_mode,
        )
        sheets.append(sheet)
        preferred_set = _add_sheet(sheets, sheet, preferred_set)

    if style_set is not None:
        _enable_style_sheet_set(sheets, style_set)

    return sheets
