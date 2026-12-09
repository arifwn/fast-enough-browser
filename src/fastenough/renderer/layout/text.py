"""Text processing for layout: white-space, transforms, tabs, and line breaking.

Implements CSS Text 3 white-space processing (collapsing, segment break
transformation, ``normal``, ``nowrap``, ``pre``, ``pre-wrap``, ``pre-line``,
``break-spaces``), ``tab-size``, ``text-transform``, combining-mark cluster
grouping, and line-break opportunities (spaces, hyphens, ``word-break``, and
``overflow-wrap``).
"""

from __future__ import annotations

import math
import unicodedata
from typing import Any

from fastenough.css import values

__all__ = [
    "apply_text_transform",
    "collapse_inline_text",
    "split_clusters",
    "tab_advance",
]

_COLLAPSIBLE_WS = frozenset({"normal", "nowrap", "pre-line"})
_PRESERVE_NEWLINES = frozenset({"pre", "pre-wrap", "pre-line", "break-spaces"})
_PRESERVE_SPACES = frozenset({"pre", "pre-wrap", "break-spaces"})
_WRAPPING_WS = frozenset({"normal", "pre-wrap", "pre-line", "break-spaces"})
_ZERO_WIDTH_CATS = frozenset({"Mn", "Me", "Cf"})
_CJK_WIDTHS = frozenset({"W", "F", "H"})


def is_wrapping_ws(ws: str) -> bool:
    """Return whether ``white-space`` value ``ws`` allows soft line wrapping."""
    return ws in _WRAPPING_WS


def preserves_spaces(ws: str) -> bool:
    """Return whether ``white-space`` value ``ws`` preserves spaces and tabs."""
    return ws in _PRESERVE_SPACES


def preserves_newlines(ws: str) -> bool:
    """Return whether ``white-space`` value ``ws`` preserves segment breaks."""
    return ws in _PRESERVE_NEWLINES


def _is_cjk_char(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in _CJK_WIDTHS


def apply_text_transform(text: str, transform: str) -> str:
    """Apply CSS ``text-transform`` to ``text``."""
    if transform == "none" or not text:
        return text
    if transform == "uppercase":
        return text.upper()
    if transform == "lowercase":
        return text.lower()
    if transform == "capitalize":
        out: list[str] = []
        at_word_start = True
        for ch in text:
            if ch.isspace() or unicodedata.category(ch).startswith("P"):
                out.append(ch)
                at_word_start = True
            elif at_word_start:
                out.append(ch.upper())
                at_word_start = False
            else:
                out.append(ch)
        return "".join(out)
    if transform == "full-width":
        out = []
        for ch in text:
            code = ord(ch)
            if ch == " ":
                out.append("\u3000")
            elif 0x21 <= code <= 0x7E:
                out.append(chr(code + 0xFEE0))
            else:
                out.append(ch)
        return "".join(out)
    return text


def split_clusters(text: str) -> list[str]:
    """Split ``text`` into base+combining-mark clusters so marks never detach."""
    if not text:
        return []
    if text.isascii():
        return list(text)
    clusters: list[str] = []
    for ch in text:
        if clusters and unicodedata.category(ch) in _ZERO_WIDTH_CATS:
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def tab_advance(
    current_x: float,
    tab_size: Any,
    space_width: float,
) -> float:
    """Return the advance width in CSS px for a tab at ``current_x``."""
    if isinstance(tab_size, values.Number):
        stop = tab_size.value * space_width
    elif isinstance(tab_size, (int, float)):
        stop = float(tab_size)
    else:
        stop = 8.0 * space_width
    if stop <= 0.0:
        return 0.0
    next_stop = (math.floor(current_x / stop + 1e-9) + 1) * stop
    return max(0.0, next_stop - current_x)


def collapse_inline_text(
    text: str,
    ws: str,
    prev_was_space: bool,
) -> tuple[str, bool]:
    """Normalize and collapse ``text`` according to ``white-space`` mode ``ws``.

    Returns ``(processed_text, ending_was_space)``.
    """
    if not text:
        return "", prev_was_space

    # Step 1: Normalize CRLF and CR to LF.
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")

    if ws in _PRESERVE_SPACES:
        # 'pre', 'pre-wrap', 'break-spaces': keep spaces, tabs, and newlines.
        return text, False

    # Collapsible spaces/tabs ('normal', 'nowrap', 'pre-line').
    if ws == "pre-line":
        # Preserve '\n', collapse spaces/tabs around '\n' and in runs.
        out: list[str] = []
        in_space = prev_was_space
        for ch in text:
            if ch == "\n":
                if out and out[-1] == " ":
                    out.pop()
                out.append("\n")
                in_space = True
            elif ch in (" ", "\t", "\f"):
                if not in_space:
                    out.append(" ")
                    in_space = True
            else:
                out.append(ch)
                in_space = False
        return "".join(out), in_space

    # 'normal' and 'nowrap': collapse spaces, tabs, and segment breaks.
    out = []
    in_space = prev_was_space
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "\n":
            # Segment break transformation: drop if adjacent to CJK, else space.
            prev_cjk = bool(out and _is_cjk_char(out[-1]))
            next_cjk = False
            j = i + 1
            while j < n and text[j] in (" ", "\t", "\f", "\n"):
                j += 1
            if j < n and _is_cjk_char(text[j]):
                next_cjk = True
            if prev_cjk or next_cjk:
                if out and out[-1] == " ":
                    out.pop()
                in_space = False
            elif not in_space:
                out.append(" ")
                in_space = True
            i += 1
        elif ch in (" ", "\t", "\f"):
            if not in_space:
                out.append(" ")
                in_space = True
            i += 1
        else:
            out.append(ch)
            in_space = False
            i += 1
    return "".join(out), in_space


def is_break_opportunity(
    cluster: str,
    ws: str,
    word_break: str,
) -> bool:
    """Return whether a line break is allowed *after* ``cluster``."""
    if ws not in _WRAPPING_WS:
        return False
    if cluster == " ":
        return True
    if word_break == "break-all":
        return True
    return cluster in ("-", "\u00ad")
