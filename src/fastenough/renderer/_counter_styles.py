"""Counter styles (CSS Counter Styles 3): the one formatter that ``counter()``,
``counters()`` and list markers share.

The predefined styles of section 6 are data in ``_counter_style_data``. This
module resolves ``extends``, applies a style's range, negative sign and pad,
and follows the fallback chain; an unknown name means ``decimal`` and ``none``
means no text. ``@counter-style`` and ``symbols()`` are out of scope (the css
layer rejects them).

Gaps (``docs/modules/renderer.md``): the Chinese, Japanese and Ethiopic long
forms of section 7 (``japanese-formal``, ``simp-chinese-informal``, ...) and
the right-to-left form of ``disclosure-closed`` are not implemented; the long
forms fall back to ``cjk-decimal`` as the spec's own fallback does.
"""

from __future__ import annotations

from typing import Any

from ._counter_style_data import STYLES

__all__ = ["counter_text", "format_counter", "marker_text", "style_suffix"]

#: Styles with a long form the spec defines in section 7; they are not
#: implemented and use ``cjk-decimal`` (their own fallback).
_LONG_FORMS = frozenset(
    {
        "japanese-informal",
        "japanese-formal",
        "korean-hangul-formal",
        "korean-hanja-informal",
        "korean-hanja-formal",
        "simp-chinese-informal",
        "simp-chinese-formal",
        "trad-chinese-informal",
        "trad-chinese-formal",
        "cjk-ideographic",
        "ethiopic-numeric",
    }
)

#: What a non-ASCII bullet is in an ASCII grid.
ASCII_BULLETS = {
    "disc": "*",
    "circle": "o",
    "square": "+",
    "disclosure-open": "v",
    "disclosure-closed": ">",
}

_MAX_FALLBACKS = 8
_DEFAULT_SUFFIX = ". "


def _resolve(name: str) -> dict[str, Any] | None:
    style = STYLES.get(name)
    if style is None:
        return None
    resolved: dict[str, Any] = {}
    chain = [style]
    seen = {name}
    while chain[-1]["system"] == "extends":
        base = chain[-1]["extends"]
        if base in seen or base not in STYLES:
            return None
        seen.add(base)
        chain.append(STYLES[base])
    for part in reversed(chain):
        for key, val in part.items():
            if key not in ("system", "extends"):
                resolved[key] = val
    resolved["system"] = chain[-1]["system"]
    return resolved


_RESOLVED: dict[str, dict[str, Any]] = {
    name: r for name in STYLES if (r := _resolve(name)) is not None
}


def _in_range(style: dict[str, Any], value: int) -> bool:
    bounds = style.get("range")
    if bounds is None:
        system = style["system"]
        # The ``auto`` range of section 3.2.
        if system in ("alphabetic", "symbolic"):
            bounds = (1, None)
        elif system == "additive":
            bounds = (0, None)
        else:
            bounds = (None, None)
    low, high = bounds
    return (low is None or value >= low) and (high is None or value <= high)


def _numeric(value: int, symbols: tuple[str, ...]) -> str:
    base = len(symbols)
    if value == 0:
        return symbols[0]
    digits: list[str] = []
    while value:
        value, rest = divmod(value, base)
        digits.append(symbols[rest])
    return "".join(reversed(digits))


def _alphabetic(value: int, symbols: tuple[str, ...]) -> str | None:
    if value < 1:
        return None
    base = len(symbols)
    digits: list[str] = []
    while value:
        value -= 1
        value, rest = divmod(value, base)
        digits.append(symbols[rest])
    return "".join(reversed(digits))


def _symbolic(value: int, symbols: tuple[str, ...]) -> str | None:
    if value < 1:
        return None
    base = len(symbols)
    symbol = symbols[(value - 1) % base]
    return symbol * ((value - 1) // base + 1)


def _additive(value: int, pairs: tuple[tuple[int, str], ...]) -> str | None:
    if value == 0:
        for weight, symbol in pairs:
            if weight == 0:
                return symbol
        return None
    parts: list[str] = []
    for weight, symbol in pairs:
        if weight == 0 or weight > value:
            continue
        count, value = divmod(value, weight)
        parts.append(symbol * count)
        if value == 0:
            break
    return "".join(parts) if value == 0 else None


def _represent(style: dict[str, Any], value: int) -> str | None:
    """The text for ``value`` in ``style`` (without prefix or suffix), or
    ``None`` when the system cannot represent it."""
    system = style["system"]
    magnitude = abs(value)
    if system == "numeric":
        text: str | None = _numeric(magnitude, style["symbols"])
    elif system == "alphabetic":
        text = _alphabetic(magnitude, style["symbols"])
    elif system == "symbolic":
        text = _symbolic(magnitude, style["symbols"])
    elif system == "additive":
        text = _additive(magnitude, style["additive"])
    elif system == "cyclic":
        symbols = style["symbols"]
        return symbols[(value - 1) % len(symbols)]
    elif system == "fixed":
        symbols = style["symbols"]
        return symbols[value - 1] if 1 <= value <= len(symbols) else None
    else:  # pragma: no cover - the data holds no other system
        return None
    if text is None:
        return None
    if value < 0:
        text = "-" + text
    pad = style.get("pad")
    if pad is not None and len(text) < pad[0]:
        text = pad[1] * (pad[0] - len(text)) + text
    return text


def format_counter(value: int, name: str, *, ascii: bool = False) -> str:
    """The representation of ``value`` in the counter style ``name``.

    Unknown names are ``decimal`` and ``none`` is the empty string. With
    ``ascii`` a style whose text is not ASCII is written as ``decimal`` (the
    bullets use :data:`ASCII_BULLETS`).
    """
    name = name.lower()
    if name == "none":
        return ""
    if name in _LONG_FORMS:
        name = "cjk-decimal"
    text = _format(value, name)
    if ascii and not text.isascii():
        if name in ASCII_BULLETS:
            return ASCII_BULLETS[name]
        return _format(value, "decimal")
    return text


def _format(value: int, name: str) -> str:
    for _ in range(_MAX_FALLBACKS):
        style = _RESOLVED.get(name)
        if style is None:
            name = "decimal"
            continue
        if _in_range(style, value):
            text = _represent(style, value)
            if text is not None:
                return text
        name = style.get("fallback", "decimal")
    return str(value)


def counter_text(value: int, name: str, *, ascii: bool = False) -> str:
    """The text ``counter()`` writes for ``value`` (an alias of
    :func:`format_counter` for call sites that read better with the name)."""
    return format_counter(value, name, ascii=ascii)


def style_suffix(name: str) -> str:
    """The suffix a marker of style ``name`` has (``". "`` by default)."""
    style = _RESOLVED.get(name.lower())
    if style is None:
        return _DEFAULT_SUFFIX
    return style.get("suffix", _DEFAULT_SUFFIX)


def marker_text(value: int, name: str, *, ascii: bool = False) -> str:
    """The marker text of a list item: the counter text plus the style's suffix."""
    name = name.lower()
    if name == "none":
        return ""
    if name in _LONG_FORMS:
        name = "cjk-decimal"
    text = _format(value, name)
    if ascii and not (text.isascii() and _suffix_for(value, name).isascii()):
        if name in ASCII_BULLETS:
            return ASCII_BULLETS[name] + " "
        return _format(value, "decimal") + _DEFAULT_SUFFIX
    return text + _suffix_for(value, name)


def _suffix_for(value: int, name: str) -> str:
    if name in _LONG_FORMS:
        name = "cjk-decimal"
    for _ in range(_MAX_FALLBACKS):
        style = _RESOLVED.get(name)
        if style is None:
            return _DEFAULT_SUFFIX
        if _in_range(style, value) and _represent(style, value) is not None:
            return style.get("suffix", _DEFAULT_SUFFIX)
        name = style.get("fallback", "decimal")
    return _DEFAULT_SUFFIX
