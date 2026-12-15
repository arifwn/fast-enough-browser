"""Text processing for layout: white-space, transforms, tabs, and line breaking.

Implements CSS Text 3 white-space processing (collapsing, segment break
transformation, driven by ``white-space-collapse`` and ``text-wrap-mode``),
``tab-size``, ``text-transform``, combining-mark cluster
grouping, and line-break opportunities (spaces, hyphens, ``word-break``, and
``overflow-wrap``).
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping
from typing import Any

from fastenough.css import values

from ..fonts.metrics import TextMeasurer

__all__ = [
    "apply_text_transform",
    "collapse_inline_text",
    "split_clusters",
    "tab_advance",
]

# Values of ``white-space-collapse``.
COLLAPSIBLE = frozenset({"collapse", "preserve-breaks"})
_PRESERVE_NEWLINES = frozenset({"preserve", "preserve-breaks", "break-spaces"})
_PRESERVE_SPACES = frozenset({"preserve", "break-spaces"})
_ZERO_WIDTH_CATS = frozenset({"Mn", "Me", "Cf"})
_CJK_WIDTHS = frozenset({"W", "F", "H"})

# UAX 14 CJK line-breaking subset for ``word-break: normal``:
# - ID: East Asian Width W or F (Han, Hiragana, Katakana, Hangul syllables,
#   Fullwidth/Wide letters) excluding OP, CL/CP/NS punctuation, and whitespace.
# - OP (no break after): ASCII/Latin ``([{¡¿``, curly open quotes U+2018/U+201C,
#   CJK/Fullwidth open brackets U+3008..U+301D, U+FF08/FF3B/FF5B/FF5F/FF62, and
#   Unicode general category ``Ps``.
# - CL/CP/NS/IS/EX (no break before): ASCII ``)]},.;:!?``, curly close quotes
#   U+2019/U+201D, U+2025/U+2026, CJK/Fullwidth close punctuation
#   U+3001..U+301F, U+FF01..U+FF64, CJK nonstarters (U+3005, U+301C, U+303B..3C,
#   U+309B..9E, U+30A0, U+30FB..FE, U+FF65/70/9E/9F), small Hiragana
#   U+3041..3096 (ぁぃぅぇぉっゃゅょゎゕゖ), small Katakana U+30A1..30F6
#   (ァィゥェォッャュョヮヵヶ), Katakana Phonetic Extensions U+31F0..U+31FF,
#   halfwidth small Katakana U+FF67..U+FF6F, and Unicode general category ``Pe``.
_OP_CHARS = frozenset(
    "([{\u00a1\u00bf\u2018\u201c"
    "\u3008\u300a\u300c\u300e\u3010\u3014\u3016\u3018\u301a\u301d"
    "\uff08\uff3b\uff5b\uff5f\uff62"
)

_NO_BREAK_BEFORE_CHARS = frozenset(
    ")]}"
    ".,;:!?"
    "\u2019\u201d\u2025\u2026"
    "\u3001\u3002\u3009\u300b\u300d\u300f\u3011\u3015\u3017\u3019\u301b\u301e\u301f"
    "\uff01\uff09\uff0c\uff0e\uff1a\uff1b\uff1f\uff3d\uff5d\uff60\uff61\uff63\uff64"
    "\u3005\u301c\u303b\u303c\u309b\u309c\u309d\u309e\u30a0\u30fb\u30fc\u30fd\u30fe"
    "\uff65\uff70\uff9e\uff9f"
    "\u3041\u3043\u3045\u3047\u3049\u3063\u3083\u3085\u3087\u308e\u3095\u3096"
    "\u30a1\u30a3\u30a5\u30a7\u30a9\u30c3\u30e3\u30e5\u30e7\u30ee\u30f5\u30f6"
    + "".join(chr(c) for c in range(0x31F0, 0x3200))
    + "".join(chr(c) for c in range(0xFF67, 0xFF70))
)


def is_wrapping(style: Mapping[str, Any]) -> bool:
    """Return whether ``style`` allows soft line wrapping."""
    return style["text-wrap-mode"] == "wrap"


def preserves_spaces(collapse: str) -> bool:
    """Return whether ``white-space-collapse`` keeps spaces and tabs."""
    return collapse in _PRESERVE_SPACES


def preserves_newlines(collapse: str) -> bool:
    """Return whether ``white-space-collapse`` keeps segment breaks."""
    return collapse in _PRESERVE_NEWLINES


# Chrome's layout units end at 2**25 px. A spacing past it would make the
# sum of a line's advances infinite.
_MAX_SPACING = float(2**25)


def _spacing_length(value: Any, font_size: float) -> float:
    if isinstance(value, (int, float)):
        length = float(value)
    elif isinstance(value, values.Percentage):
        length = value.value / 100.0 * font_size
    elif isinstance(value, values.Calc):
        length = float(value.resolve(font_size))
    else:
        return 0.0  # normal
    if math.isnan(length):
        return 0.0
    return max(-_MAX_SPACING, min(length, _MAX_SPACING))


def text_spacing(
    style: Mapping[str, Any], measurer: TextMeasurer
) -> tuple[float, float]:
    """The ``letter-spacing`` and ``word-spacing`` of ``style``, snapped."""
    letter = style["letter-spacing"]
    word = style["word-spacing"]
    if (letter == "normal" or letter == 0.0) and (word == "normal" or word == 0.0):
        return 0.0, 0.0
    size = float(style["font-size"])
    return (
        measurer.snap_inline(_spacing_length(letter, size)),
        measurer.snap_inline(_spacing_length(word, size)),
    )


def cluster_count(text: str) -> int:
    """How many clusters ``text`` has: a combining mark adds none."""
    if text.isascii():
        return len(text)
    return sum(unicodedata.category(ch) not in _ZERO_WIDTH_CATS for ch in text)


def spacing_width(text: str, letter: float, word: float) -> float:
    """What the spacing of :func:`text_spacing` adds to the width of ``text``:
    ``letter`` after every cluster and ``word`` for every space and no-break
    space."""
    added = letter * cluster_count(text) if letter else 0.0
    if word:
        added += word * (text.count(" ") + text.count("\xa0"))
    return added


def measure_text(text: str, style: Mapping[str, Any], measurer: TextMeasurer) -> float:
    """The advance width of ``text`` with its spacing."""
    width = measurer.measure_width(text, style)
    letter, word = text_spacing(style, measurer)
    if letter or word:
        width += spacing_width(text, letter, word)
    return width


def _is_cjk_char(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in _CJK_WIDTHS


def is_op_char(ch: str) -> bool:
    """Return whether ``ch`` is opening punctuation (UAX 14 OP; no break after)."""
    return ch in _OP_CHARS or unicodedata.category(ch) == "Ps"


def is_no_break_before_char(ch: str) -> bool:
    """Return whether ``ch`` prohibits a break before it (UAX 14 CL/CP/NS/IS/EX)."""
    return ch in _NO_BREAK_BEFORE_CHARS or unicodedata.category(ch) == "Pe"


def is_id_char(ch: str) -> bool:
    """Return whether ``ch`` is a UAX 14 ID-like wide/fullwidth character."""
    if ord(ch) < 0x80:
        return False
    if ch in _OP_CHARS or ch in _NO_BREAK_BEFORE_CHARS:
        return False
    if unicodedata.east_asian_width(ch) not in ("W", "F"):
        return False
    cat = unicodedata.category(ch)
    return cat not in ("Ps", "Pe", "Zs", "Zl", "Zp")


def is_cjk_break_between(prev_ch: str, curr_ch: str) -> bool:
    """Return whether UAX 14 CJK rules allow breaking between ``prev_ch`` and ``curr_ch``."""
    if ord(prev_ch) < 0x80 and ord(curr_ch) < 0x80:
        return False
    if is_op_char(prev_ch) or is_no_break_before_char(curr_ch):
        return False
    return is_id_char(prev_ch) or is_id_char(curr_ch)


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
    """Split ``text`` into base+combining-mark clusters so marks never detach.

    Soft hyphen (U+00AD) and zero-width space (U+200B) are kept as standalone
    items rather than attaching to the preceding character.
    """
    if not text:
        return []
    if text.isascii():
        return list(text)
    clusters: list[str] = []
    for ch in text:
        if ch in ("\u00ad", "\u200b"):
            clusters.append(ch)
        elif (
            clusters
            and clusters[-1] not in ("\u00ad", "\u200b")
            and unicodedata.category(ch) in _ZERO_WIDTH_CATS
        ):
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
    collapse: str,
    prev_was_space: bool,
) -> tuple[str, bool]:
    """Normalize and collapse ``text`` according to ``white-space-collapse``.

    Returns ``(processed_text, ending_was_space)``.
    """
    if not text:
        return "", prev_was_space

    # Step 1: Normalize CRLF and CR to LF.
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")

    if collapse in _PRESERVE_SPACES:
        # 'preserve', 'break-spaces': keep spaces, tabs, and newlines.
        return text, False

    # Collapsible spaces/tabs ('collapse', 'preserve-breaks').
    if collapse == "preserve-breaks":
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

    # 'collapse': collapse spaces, tabs, and segment breaks.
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
