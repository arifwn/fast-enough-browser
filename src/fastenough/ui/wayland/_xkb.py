"""Pure Python XKB text keymap parser and keysym/text lookup (ADR 0043).

Parses the compiled ``xkb_v1`` text keymap sent by Wayland compositors
(``xkb_keycodes``, ``xkb_types``, ``xkb_compatibility``, ``xkb_symbols``).
Dead keys and compose sequences are not implemented yet: dead-key keysyms
produce their keysym with empty text (``""``).
"""

from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files

__all__ = [
    "MAX_BRACE_DEPTH",
    "MAX_KEYMAP_BYTES",
    "MOD_CONTROL",
    "MOD_LOCK",
    "MOD_MOD1",
    "MOD_MOD2",
    "MOD_MOD3",
    "MOD_MOD4",
    "MOD_MOD5",
    "MOD_SHIFT",
    "KeyLookup",
    "Keymap",
    "XkbParseError",
    "is_dead_keysym",
    "keysym_name",
    "keysym_to_text",
]

MAX_KEYMAP_BYTES = 2 * 1024 * 1024
MAX_BRACE_DEPTH = 16
MAX_TOKENS = 250_000

MOD_SHIFT = 0x01
MOD_LOCK = 0x02
MOD_CONTROL = 0x04
MOD_MOD1 = 0x08
MOD_MOD2 = 0x10
MOD_MOD3 = 0x20
MOD_MOD4 = 0x40
MOD_MOD5 = 0x80

REAL_MODIFIERS: dict[str, int] = {
    "Shift": MOD_SHIFT,
    "Lock": MOD_LOCK,
    "Control": MOD_CONTROL,
    "Ctrl": MOD_CONTROL,
    "Mod1": MOD_MOD1,
    "Mod2": MOD_MOD2,
    "Mod3": MOD_MOD3,
    "Mod4": MOD_MOD4,
    "Mod5": MOD_MOD5,
    "none": 0,
    "None": 0,
    "all": 0xFF,
}

_U_KEYSYM_RE = re.compile(r"^U([0-9a-fA-F]{4,6})$")


class XkbParseError(ValueError):
    """Invalid, truncated or hostile XKB keymap."""


@dataclass(frozen=True, slots=True)
class KeyLookup:
    """Result of resolving a keycode, group and modifier state."""

    keysym: int
    text: str
    group: int
    level: int
    consumed_mods: int
    name: str | None = None


@cache
def _keysym_tables() -> tuple[dict[str, int], dict[int, str], dict[int, str]]:
    packed = files("fastenough") / "ui/wayland/data/keysyms.tsv.gz"
    raw = gzip.decompress(packed.read_bytes()).decode("utf-8")
    by_name: dict[str, int] = {"NoSymbol": 0, "VoidSymbol": 0xFFFFFF}
    by_code_name: dict[int, str] = {0: "NoSymbol", 0xFFFFFF: "VoidSymbol"}
    to_char: dict[int, str] = {}
    for line in raw.splitlines():
        if not line or line.startswith("#"):
            continue
        name, hex_ks, hex_cp = line.split("\t")
        ks = int(hex_ks, 16)
        by_name.setdefault(name, ks)
        by_code_name.setdefault(ks, name)
        if hex_cp:
            cp = int(hex_cp, 16)
            if 0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF):
                to_char.setdefault(ks, chr(cp))
    return by_name, by_code_name, to_char


@cache
def _upper_keysym_map() -> dict[int, int]:
    """Map lowercase non-Latin-1 keysyms from our table to uppercase keysyms."""
    by_name, _by_code_name, to_char = _keysym_tables()
    char_to_ks: dict[str, int] = {}
    for ks, ch in to_char.items():
        if ks < 0xFF00:
            char_to_ks.setdefault(ch, ks)
    # Prefer canonical names without deprecated aliases.
    _ = by_name
    upper: dict[int, int] = {}
    for ks, ch in to_char.items():
        if ks >= 0xFF00:
            continue
        up = ch.upper()
        if len(up) == 1 and up != ch:
            target = char_to_ks.get(up)
            if target is not None:
                upper[ks] = target
    return upper


def is_dead_keysym(keysym: int) -> bool:
    """Whether ``keysym`` is an XKB dead key (``0xFE50``..``0xFE9F``)."""
    return 0xFE50 <= keysym <= 0xFE9F


def keysym_name(keysym: int) -> str | None:
    """Return the canonical name for ``keysym``, or ``None`` if unnamed."""
    _, by_code_name, _ = _keysym_tables()
    name = by_code_name.get(keysym)
    if name is not None:
        return name
    if 0x01000100 <= keysym <= 0x0110FFFF:
        return f"U{keysym - 0x01000000:04X}"
    return None


def keysym_to_text(keysym: int) -> str:
    """Return the Unicode text for ``keysym``, or ``""`` if none."""
    if keysym == 0 or is_dead_keysym(keysym):
        return ""
    _, _, to_char = _keysym_tables()
    ch = to_char.get(keysym)
    if ch is not None:
        return ch
    if 0x01000000 <= keysym <= 0x0110FFFF:
        cp = keysym - 0x01000000
        if 0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF):
            return chr(cp)
    return ""


def _parse_keysym_token(token: str) -> int:
    if token.startswith(("0x", "0X")):
        try:
            return int(token, 16)
        except ValueError as exc:
            raise XkbParseError(f"invalid hex keysym {token!r}") from exc
    by_name, _, _ = _keysym_tables()
    ks = by_name.get(token)
    if ks is not None:
        return ks
    m = _U_KEYSYM_RE.match(token)
    if m:
        cp = int(m.group(1), 16)
        if 0x0020 <= cp <= 0x007E or 0x00A0 <= cp <= 0x00FF:
            return cp
        if 0x0100 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF):
            return 0x01000000 + cp
    if token.isdigit():
        return int(token, 10)
    if len(token) == 1:
        return ord(token)
    return 0


def _is_lower_keysym(ks: int) -> bool:
    if 0x61 <= ks <= 0x7A or 0xE0 <= ks <= 0xF6 or 0xF8 <= ks <= 0xFE:
        return True
    if ks in _upper_keysym_map():
        return True
    if 0x01000100 <= ks <= 0x0110FFFF:
        ch = chr(ks - 0x01000000)
        return ch.islower()
    return False


def _is_upper_keysym(ks: int) -> bool:
    if 0x41 <= ks <= 0x5A or 0xC0 <= ks <= 0xD6 or 0xD8 <= ks <= 0xDE:
        return True
    _, _, to_char = _keysym_tables()
    ch = to_char.get(ks)
    if ch is not None and ks < 0xFF00:
        return ch.isupper()
    if 0x01000100 <= ks <= 0x0110FFFF:
        return chr(ks - 0x01000000).isupper()
    return False


def _keysym_to_upper(ks: int) -> int:
    if 0x61 <= ks <= 0x7A or 0xE0 <= ks <= 0xF6 or 0xF8 <= ks <= 0xFE:
        return ks - 0x20
    if ks == 0xFF:
        return 0x13BE
    mapped = _upper_keysym_map().get(ks)
    if mapped is not None:
        return mapped
    if 0x01000100 <= ks <= 0x0110FFFF:
        ch = chr(ks - 0x01000000)
        up = ch.upper()
        if len(up) == 1 and up != ch:
            cp = ord(up)
            if 0x0020 <= cp <= 0x007E or 0x00A0 <= cp <= 0x00FF:
                return cp
            return 0x01000000 + cp
    return ks


def _is_keypad_keysym(ks: int) -> bool:
    return 0xFF80 <= ks <= 0xFFBD or ks in (0x1000FF74, 0x1000FF75)


@dataclass(slots=True)
class _RawKeyType:
    name: str
    mods_expr: tuple[str, ...] = ()
    maps: list[tuple[tuple[str, ...], int]] = field(default_factory=list)
    preserves: list[tuple[tuple[str, ...], tuple[str, ...]]] = field(
        default_factory=list
    )


@dataclass(frozen=True, slots=True)
class _KeyType:
    name: str
    mods_mask: int
    map: dict[int, int]
    preserve: dict[int, int]


@dataclass(slots=True)
class _InterpretRule:
    keysym: int | None  # None means Any
    predicate: str
    mods_expr: tuple[str, ...]
    virtual_modifier: str | None = None
    use_modmap_level1: bool = False
    repeat: bool | None = None


@dataclass(slots=True)
class _RawKeySymEntry:
    groups: dict[int, tuple[int, ...]] = field(default_factory=dict)
    default_type: str | None = None
    group_types: dict[int, str] = field(default_factory=dict)
    group_wrap: str = "wrap"  # "wrap", "clamp", "redirect"
    redirect_group: int = 1
    repeat: bool | None = None


@dataclass(frozen=True, slots=True)
class _CompiledKey:
    xkb_keycode: int
    name: str
    groups: tuple[tuple[int, ...], ...]
    group_types: tuple[_KeyType, ...]
    group_wrap: str
    redirect_group: int
    repeats: bool


_PUNCT = frozenset("{}[]();,=+!~.")


def _tokenize(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    n = len(text)
    i = 0
    brace_depth = 0
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                nl = text.find("\n", i + 2)
                i = n if nl < 0 else nl + 1
                continue
            if nxt == "*":
                end = text.find("*/", i + 2)
                if end < 0:
                    raise XkbParseError("unterminated block comment")
                i = end + 2
                continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n and text[i] != '"':
                if text[i] == "\\":
                    i += 1
                    if i >= n:
                        raise XkbParseError("unterminated escape in string")
                buf.append(text[i])
                i += 1
            if i >= n:
                raise XkbParseError("unterminated string literal")
            i += 1
            tokens.append(("STR", "".join(buf)))
        elif ch == "<":
            end = text.find(">", i + 1)
            if end < 0 or end - i > 64:
                raise XkbParseError("unterminated keycode name")
            inner = text[i + 1 : end]
            if not inner or any(c.isspace() for c in inner):
                raise XkbParseError(f"invalid keycode name <{inner}>")
            tokens.append(("KEY", inner))
            i = end + 1
        elif ch in _PUNCT:
            if ch == "{":
                brace_depth += 1
                if brace_depth > MAX_BRACE_DEPTH:
                    raise XkbParseError("excessive brace nesting in XKB keymap")
            elif ch == "}":
                brace_depth -= 1
                if brace_depth < 0:
                    raise XkbParseError("unmatched closing brace")
            tokens.append((ch, ch))
            i += 1
        elif (
            (ch == "-" and i + 1 < n and text[i + 1].isdigit())
            or ch.isalnum()
            or ch == "_"
        ):
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            tokens.append(("IDENT", text[i:j]))
            i = j
        elif ch == "-":
            tokens.append(("-", "-"))
            i += 1
        else:
            raise XkbParseError(f"unexpected character {ch!r} in XKB keymap")
        if len(tokens) > MAX_TOKENS:
            raise XkbParseError("XKB keymap exceeds token limit")
    if brace_depth != 0:
        raise XkbParseError("unclosed brace in XKB keymap")
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)
        self.code_to_name: dict[int, str] = {}
        self.name_to_code: dict[str, int] = {}
        self.aliases: dict[str, str] = {}
        self.vmod_decls: dict[str, int] = {}
        self.raw_types: dict[str, _RawKeyType] = {}
        self.interpret_default_repeat = False
        self.interpret_default_level1 = False
        self.interprets: list[_InterpretRule] = []
        self.group_names: dict[int, str] = {}
        self.modmap: dict[str, int] = {}
        self.raw_symbols: dict[str, _RawKeySymEntry] = {}

    def peek(self, offset: int = 0) -> tuple[str, str]:
        idx = self.pos + offset
        return self.tokens[idx] if idx < self.n else ("EOF", "")

    def advance(self) -> tuple[str, str]:
        if self.pos >= self.n:
            raise XkbParseError("unexpected end of XKB keymap")
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, kind: str) -> str:
        tok_kind, tok_val = self.advance()
        if tok_kind != kind:
            raise XkbParseError(f"expected {kind!r}, got {tok_kind!r} ({tok_val!r})")
        return tok_val

    def skip_balanced(self, open_ch: str, close_ch: str) -> None:
        self.expect(open_ch)
        depth = 1
        while depth > 0:
            kind, _ = self.advance()
            if kind == open_ch:
                depth += 1
            elif kind == close_ch:
                depth -= 1

    def skip_to_semicolon(self) -> None:
        while self.pos < self.n:
            kind, _ = self.peek()
            if kind == ";":
                self.advance()
                return
            if kind == "}":
                return
            if kind == "{":
                self.skip_balanced("{", "}")
            else:
                self.advance()
        raise XkbParseError("unexpected EOF before ';'")

    def parse(self) -> None:
        if self.n == 0:
            raise XkbParseError("empty XKB keymap")
        if self.peek() == ("IDENT", "xkb_keymap"):
            self.advance()
            if self.peek()[0] == "STR":
                self.advance()
            self.expect("{")
            while self.peek()[0] != "}":
                self._parse_section()
            self.expect("}")
            if self.peek()[0] == ";":
                self.advance()
        else:
            while self.pos < self.n:
                self._parse_section()
        if self.pos != self.n:
            raise XkbParseError("trailing tokens after xkb_keymap")
        if not self.code_to_name or not self.raw_symbols:
            raise XkbParseError("keymap missing xkb_keycodes or xkb_symbols")

    def _parse_section(self) -> None:
        name = self.expect("IDENT")
        if self.peek()[0] == "STR":
            self.advance()
        self.expect("{")
        if name == "xkb_keycodes":
            self._parse_keycodes()
        elif name == "xkb_types":
            self._parse_types()
        elif name == "xkb_compatibility":
            self._parse_compat()
        elif name == "xkb_symbols":
            self._parse_symbols()
        else:
            while self.peek()[0] != "}":
                if self.peek()[0] == "{":
                    self.skip_balanced("{", "}")
                else:
                    self.advance()
        self.expect("}")
        if self.peek()[0] == ";":
            self.advance()

    def _parse_keycodes(self) -> None:
        while self.peek()[0] != "}":
            kind, val = self.peek()
            if kind == "KEY":
                key_name = self.advance()[1]
                self.expect("=")
                code_str = self.expect("IDENT")
                try:
                    code = int(code_str, 0)
                except ValueError as exc:
                    raise XkbParseError(f"invalid keycode {code_str!r}") from exc
                self.expect(";")
                self.code_to_name[code] = key_name
                self.name_to_code[key_name] = code
            elif kind == "IDENT" and val == "alias":
                self.advance()
                alias_name = self.expect("KEY")
                self.expect("=")
                target = self.expect("KEY")
                self.expect(";")
                self.aliases[alias_name] = target
            else:
                self.skip_to_semicolon()

    def _parse_mod_expr(self, stop_tokens: set[str]) -> tuple[str, ...]:
        parts: list[str] = []
        while self.peek()[0] not in stop_tokens:
            kind, val = self.advance()
            if kind == "IDENT":
                parts.append(val)
            elif kind == "+":
                continue
            else:
                raise XkbParseError(f"unexpected token {kind!r} in modifier expr")
        return tuple(parts)

    def _parse_virtual_modifiers(self) -> None:
        while self.peek()[0] != ";":
            name = self.expect("IDENT")
            mask = 0
            if self.peek()[0] == "=":
                self.advance()
                mask = int(self.expect("IDENT"), 0)
            self.vmod_decls.setdefault(name, 0)
            if mask:
                self.vmod_decls[name] = mask
            if self.peek()[0] == ",":
                self.advance()
        self.expect(";")

    def _parse_types(self) -> None:
        while self.peek()[0] != "}":
            kind, val = self.peek()
            if kind == "IDENT" and val == "virtual_modifiers":
                self.advance()
                self._parse_virtual_modifiers()
            elif kind == "IDENT" and val == "type":
                self.advance()
                tname = self.expect("STR")
                self.expect("{")
                raw = _RawKeyType(tname)
                while self.peek()[0] != "}":
                    fk, fval = self.peek()
                    if fk == "IDENT" and fval == "modifiers":
                        self.advance()
                        self.expect("=")
                        raw.mods_expr = self._parse_mod_expr({";"})
                        self.expect(";")
                    elif fk == "IDENT" and fval == "map":
                        self.advance()
                        self.expect("[")
                        expr = self._parse_mod_expr({"]"})
                        self.expect("]")
                        self.expect("=")
                        lvl = int(self.expect("IDENT"), 0)
                        self.expect(";")
                        raw.maps.append((expr, lvl))
                    elif fk == "IDENT" and fval == "preserve":
                        self.advance()
                        self.expect("[")
                        expr = self._parse_mod_expr({"]"})
                        self.expect("]")
                        self.expect("=")
                        p_expr = self._parse_mod_expr({";"})
                        self.expect(";")
                        raw.preserves.append((expr, p_expr))
                    else:
                        self.skip_to_semicolon()
                self.expect("}")
                if self.peek()[0] == ";":
                    self.advance()
                self.raw_types[tname] = raw
            else:
                self.skip_to_semicolon()

    def _parse_compat(self) -> None:
        while self.peek()[0] != "}":
            kind, val = self.peek()
            if kind == "IDENT" and val == "virtual_modifiers":
                self.advance()
                self._parse_virtual_modifiers()
            elif kind == "IDENT" and val == "interpret":
                self.advance()
                if self.peek()[0] == ".":
                    self.advance()
                    attr = self.expect("IDENT")
                    self.expect("=")
                    rhs = self.expect("IDENT")
                    self.expect(";")
                    if attr == "repeat":
                        self.interpret_default_repeat = rhs in ("True", "true", "yes")
                    elif attr == "useModMapMods":
                        self.interpret_default_level1 = rhs == "level1"
                    continue
                sym_tok = self.expect("IDENT")
                keysym = None if sym_tok == "Any" else _parse_keysym_token(sym_tok)
                predicate = "AnyOfOrNone"
                mods_expr: tuple[str, ...] = ("all",)
                if self.peek()[0] == "+":
                    self.advance()
                    predicate = self.expect("IDENT")
                    if self.peek()[0] == "(":
                        self.advance()
                        mods_expr = self._parse_mod_expr({")"})
                        self.expect(")")
                    else:
                        mods_expr = (predicate,)
                        predicate = "Exactly"
                self.expect("{")
                rule = _InterpretRule(
                    keysym=keysym,
                    predicate=predicate,
                    mods_expr=mods_expr,
                    use_modmap_level1=self.interpret_default_level1,
                    repeat=None,
                )
                while self.peek()[0] != "}":
                    fk, fval = self.peek()
                    if fk == "IDENT" and fval == "virtualModifier":
                        self.advance()
                        self.expect("=")
                        rule.virtual_modifier = self.expect("IDENT")
                        self.expect(";")
                    elif fk == "IDENT" and fval == "useModMapMods":
                        self.advance()
                        self.expect("=")
                        rule.use_modmap_level1 = self.expect("IDENT") == "level1"
                        self.expect(";")
                    elif fk == "IDENT" and fval == "repeat":
                        self.advance()
                        self.expect("=")
                        rule.repeat = self.expect("IDENT") in ("True", "true", "yes")
                        self.expect(";")
                    else:
                        self.skip_to_semicolon()
                self.expect("}")
                if self.peek()[0] == ";":
                    self.advance()
                self.interprets.append(rule)
            else:
                self.skip_to_semicolon()

    def _parse_group_index(self) -> int:
        self.expect("[")
        raw = self.expect("IDENT")
        self.expect("]")
        if raw.startswith("Group"):
            return int(raw[5:], 10)
        return int(raw, 10)

    def _parse_symbol_list(self) -> tuple[int, ...]:
        self.expect("[")
        syms: list[int] = []
        while self.peek()[0] != "]":
            if self.peek()[0] == ",":
                self.advance()
                continue
            tok_kind, tok_val = self.advance()
            if tok_kind == "IDENT":
                syms.append(_parse_keysym_token(tok_val))
            elif tok_kind == "{":
                # Multiple keysyms on one level (rare); take first.
                inner: list[int] = []
                while self.peek()[0] != "}":
                    ik, iv = self.advance()
                    if ik == "IDENT":
                        inner.append(_parse_keysym_token(iv))
                self.expect("}")
                syms.append(inner[0] if inner else 0)
            else:
                raise XkbParseError(
                    f"unexpected token {tok_kind!r} ({tok_val!r}) in symbol list"
                )
        self.expect("]")
        return tuple(syms)

    def _parse_symbols(self) -> None:
        while self.peek()[0] != "}":
            kind, val = self.peek()
            if kind == "IDENT" and val in ("override", "replace", "augment"):
                self.advance()
                kind, val = self.peek()
            if kind == "IDENT" and val == "name":
                self.advance()
                g = self._parse_group_index()
                self.expect("=")
                gname = self.expect("STR")
                self.expect(";")
                self.group_names[g] = gname
            elif kind == "IDENT" and val == "modifier_map":
                self.advance()
                mod_name = self.expect("IDENT")
                mod_mask = REAL_MODIFIERS.get(mod_name)
                if mod_mask is None:
                    raise XkbParseError(f"unknown real modifier {mod_name!r}")
                self.expect("{")
                while self.peek()[0] != "}":
                    tk, tv = self.advance()
                    if tk == ",":
                        continue
                    if tk == "KEY":
                        self.modmap[tv] = self.modmap.get(tv, 0) | mod_mask
                    elif tk == "IDENT":
                        self.modmap[f"sym:{tv}"] = (
                            self.modmap.get(f"sym:{tv}", 0) | mod_mask
                        )
                self.expect("}")
                if self.peek()[0] == ";":
                    self.advance()
            elif kind == "IDENT" and val == "key":
                self.advance()
                key_name = self.expect("KEY")
                entry = self.raw_symbols.setdefault(key_name, _RawKeySymEntry())
                self.expect("{")
                self._parse_key_body(entry)
                self.expect("}")
                if self.peek()[0] == ";":
                    self.advance()
            else:
                self.skip_to_semicolon()

    def _parse_key_body(self, entry: _RawKeySymEntry) -> None:
        while self.peek()[0] != "}":
            kind, val = self.peek()
            if kind == ",":
                self.advance()
                continue
            if kind == "[":
                entry.groups[1] = self._parse_symbol_list()
                continue
            if kind != "IDENT":
                raise XkbParseError(f"unexpected token {kind!r} in key body")
            self.advance()
            if val == "symbols":
                g = self._parse_group_index()
                self.expect("=")
                entry.groups[g] = self._parse_symbol_list()
            elif val == "type":
                if self.peek()[0] == "[":
                    g = self._parse_group_index()
                    self.expect("=")
                    entry.group_types[g] = self.expect("STR")
                else:
                    self.expect("=")
                    entry.default_type = self.expect("STR")
            elif val == "repeat":
                self.expect("=")
                entry.repeat = self.expect("IDENT") in ("True", "true", "yes")
            elif val in ("groupsClamp", "groupsWrap"):
                entry.group_wrap = "clamp" if val == "groupsClamp" else "wrap"
            elif val == "groupsRedirect":
                self.expect("=")
                gname = self.expect("IDENT")
                entry.group_wrap = "redirect"
                entry.redirect_group = int(gname.removeprefix("Group"), 10)
            else:
                # Skip actions, virtualMods, overlay, etc. inside key {...}.
                while self.peek()[0] not in (",", "}"):
                    pk, _ = self.peek()
                    if pk == "[":
                        self.skip_balanced("[", "]")
                    elif pk == "(":
                        self.skip_balanced("(", ")")
                    elif pk == "{":
                        self.skip_balanced("{", "}")
                    else:
                        self.advance()


def _eval_mods(expr: tuple[str, ...], vmods: dict[str, int]) -> int:
    mask = 0
    for name in expr:
        if name in REAL_MODIFIERS:
            mask |= REAL_MODIFIERS[name]
        else:
            mask |= vmods.get(name, 0)
    return mask


def _match_interpret(
    rule: _InterpretRule, real_mask: int, vmods: dict[str, int]
) -> bool:
    rule_mods = _eval_mods(rule.mods_expr, vmods)
    pred = rule.predicate
    if pred == "AnyOfOrNone":
        return True
    if pred == "AnyOf":
        return (real_mask & rule_mods) != 0
    if pred == "AllOf":
        return (real_mask & rule_mods) == rule_mods
    if pred == "Exactly":
        return real_mask == rule_mods
    if pred == "NoneOf":
        return (real_mask & rule_mods) == 0
    return False


def _pick_auto_type(
    syms: tuple[int, ...], types_by_name: dict[str, _KeyType]
) -> _KeyType:
    n = len(syms)
    if n <= 1:
        name = "ONE_LEVEL"
    elif n == 2:
        if _is_lower_keysym(syms[0]) and _is_upper_keysym(syms[1]):
            name = "ALPHABETIC"
        elif _is_keypad_keysym(syms[0]) or _is_keypad_keysym(syms[1]):
            name = "KEYPAD"
        else:
            name = "TWO_LEVEL"
    elif n <= 4:
        if _is_lower_keysym(syms[0]) and _is_upper_keysym(syms[1]):
            if (
                n == 4
                and _is_lower_keysym(syms[2])
                and _is_upper_keysym(syms[3])
                and "FOUR_LEVEL_ALPHABETIC" in types_by_name
            ):
                name = "FOUR_LEVEL_ALPHABETIC"
            elif "FOUR_LEVEL_SEMIALPHABETIC" in types_by_name:
                name = "FOUR_LEVEL_SEMIALPHABETIC"
            elif "FOUR_LEVEL_ALPHABETIC" in types_by_name:
                name = "FOUR_LEVEL_ALPHABETIC"
            else:
                name = "FOUR_LEVEL"
        elif (
            _is_keypad_keysym(syms[0]) or _is_keypad_keysym(syms[1])
        ) and "FOUR_LEVEL_KEYPAD" in types_by_name:
            name = "FOUR_LEVEL_KEYPAD"
        else:
            name = "FOUR_LEVEL"
    else:
        if _is_lower_keysym(syms[0]) and _is_upper_keysym(syms[1]):
            if (
                n >= 4
                and _is_lower_keysym(syms[2])
                and _is_upper_keysym(syms[3])
                and "EIGHT_LEVEL_ALPHABETIC" in types_by_name
            ):
                name = "EIGHT_LEVEL_ALPHABETIC"
            elif "EIGHT_LEVEL_SEMIALPHABETIC" in types_by_name:
                name = "EIGHT_LEVEL_SEMIALPHABETIC"
            else:
                name = "EIGHT_LEVEL"
        else:
            name = "EIGHT_LEVEL"

    t = types_by_name.get(name)
    if t is not None:
        return t
    for fallback in ("TWO_LEVEL", "ONE_LEVEL"):
        if fallback in types_by_name:
            return types_by_name[fallback]
    return _KeyType("ONE_LEVEL", 0, {}, {})


class Keymap:
    """Compiled XKB keymap supporting group/level/modifier lookup."""

    def __init__(
        self,
        *,
        group_names: tuple[str, ...],
        virtual_modifiers: dict[str, int],
        keys: dict[int, _CompiledKey],
    ) -> None:
        self._group_names = group_names
        self._virtual_modifiers = virtual_modifiers
        self._keys = keys

    @classmethod
    def from_bytes(cls, data: bytes | bytearray | memoryview) -> Keymap:
        """Parse an ``xkb_v1`` keymap buffer (NUL-terminated UTF-8)."""
        if len(data) > MAX_KEYMAP_BYTES:
            raise XkbParseError(
                f"keymap size {len(data)} exceeds {MAX_KEYMAP_BYTES} byte limit"
            )
        raw = bytes(data).split(b"\x00", 1)[0]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise XkbParseError(f"keymap is not valid UTF-8: {exc}") from exc
        return cls.parse(text)

    @classmethod
    def parse(cls, text: str) -> Keymap:
        """Parse an XKB text keymap string."""
        if len(text) > MAX_KEYMAP_BYTES:
            raise XkbParseError(
                f"keymap length {len(text)} exceeds {MAX_KEYMAP_BYTES} limit"
            )
        tokens = _tokenize(text)
        parser = _Parser(tokens)
        parser.parse()

        def resolve_name(name: str) -> str:
            seen: set[str] = set()
            cur = name
            while cur in parser.aliases and cur not in seen:
                seen.add(cur)
                cur = parser.aliases[cur]
            return cur

        # Merge aliased symbols onto canonical key names.
        merged_symbols: dict[str, _RawKeySymEntry] = {}
        for name, entry in parser.raw_symbols.items():
            canon = resolve_name(name)
            dst = merged_symbols.setdefault(canon, _RawKeySymEntry())
            dst.groups.update(entry.groups)
            if entry.default_type is not None:
                dst.default_type = entry.default_type
            dst.group_types.update(entry.group_types)
            if entry.group_wrap != "wrap":
                dst.group_wrap = entry.group_wrap
                dst.redirect_group = entry.redirect_group
            if entry.repeat is not None:
                dst.repeat = entry.repeat

        # Resolve modmap keys (aliases + any keysym modmap entries).
        key_modmap: dict[str, int] = {}
        sym_modmap: dict[int, int] = {}
        for k, mask in parser.modmap.items():
            if k.startswith("sym:"):
                sym_modmap[_parse_keysym_token(k[4:])] = mask
            else:
                canon = resolve_name(k)
                key_modmap[canon] = key_modmap.get(canon, 0) | mask
        if sym_modmap:
            for kname, entry in merged_symbols.items():
                for syms in entry.groups.values():
                    for ks in syms:
                        if ks in sym_modmap:
                            key_modmap[kname] = (
                                key_modmap.get(kname, 0) | sym_modmap[ks]
                            )

        # Map virtual modifiers via compatibility interpret rules + modmap.
        vmods = dict(parser.vmod_decls)
        for kname, real_mask in key_modmap.items():
            if real_mask == 0:
                continue
            entry = merged_symbols.get(kname)
            if entry is None:
                continue
            for g in sorted(entry.groups):
                syms = entry.groups[g]
                for idx, ks in enumerate(syms):
                    if ks == 0:
                        continue
                    for rule in parser.interprets:
                        if rule.keysym is not None and rule.keysym != ks:
                            continue
                        if rule.use_modmap_level1 and idx != 0:
                            continue
                        if _match_interpret(rule, real_mask, vmods):
                            if rule.virtual_modifier:
                                vmods[rule.virtual_modifier] = (
                                    vmods.get(rule.virtual_modifier, 0) | real_mask
                                )
                            break

        # Compile key types with concrete modifier bitmasks.
        types_by_name: dict[str, _KeyType] = {}
        for tname, raw_t in parser.raw_types.items():
            mods_mask = _eval_mods(raw_t.mods_expr, vmods)
            tmap: dict[int, int] = {}
            tpres: dict[int, int] = {}
            for expr, lvl in raw_t.maps:
                tmap[_eval_mods(expr, vmods)] = lvl
            for expr, pexpr in raw_t.preserves:
                tpres[_eval_mods(expr, vmods)] = _eval_mods(pexpr, vmods)
            types_by_name[tname] = _KeyType(tname, mods_mask, tmap, tpres)

        # Compile keys indexed by XKB keycode.
        compiled_keys: dict[int, _CompiledKey] = {}
        max_group = max(parser.group_names, default=1)
        for kname, entry in merged_symbols.items():
            code = parser.name_to_code.get(kname)
            if code is None or not entry.groups:
                continue
            num_g = max(entry.groups)
            max_group = max(max_group, num_g)
            groups_list: list[tuple[int, ...]] = []
            types_list: list[_KeyType] = []
            for g in range(1, num_g + 1):
                syms = entry.groups.get(g, ())
                groups_list.append(syms)
                explicit = entry.group_types.get(g) or entry.default_type
                if explicit is not None and explicit in types_by_name:
                    types_list.append(types_by_name[explicit])
                else:
                    types_list.append(_pick_auto_type(syms, types_by_name))

            # Repeat defaults to True unless a matching interpret says repeat=False.
            repeats = True
            if entry.repeat is not None:
                repeats = entry.repeat
            else:
                real_mask = key_modmap.get(kname, 0)
                first_ks = groups_list[0][0] if groups_list[0] else 0
                if first_ks:
                    for rule in parser.interprets:
                        if rule.keysym is not None and rule.keysym != first_ks:
                            continue
                        if _match_interpret(rule, real_mask, vmods):
                            repeats = (
                                rule.repeat
                                if rule.repeat is not None
                                else parser.interpret_default_repeat
                            )
                            break

            compiled_keys[code] = _CompiledKey(
                xkb_keycode=code,
                name=kname,
                groups=tuple(groups_list),
                group_types=tuple(types_list),
                group_wrap=entry.group_wrap,
                redirect_group=entry.redirect_group,
                repeats=repeats,
            )

        gnames = tuple(
            parser.group_names.get(g, f"Group {g}") for g in range(1, max_group + 1)
        )
        return cls(
            group_names=gnames,
            virtual_modifiers=vmods,
            keys=compiled_keys,
        )

    @property
    def group_names(self) -> tuple[str, ...]:
        return self._group_names

    @property
    def num_groups(self) -> int:
        return len(self._group_names)

    @property
    def virtual_modifiers(self) -> dict[str, int]:
        return dict(self._virtual_modifiers)

    def key_repeats(self, evdev_keycode: int) -> bool:
        """Whether ``evdev_keycode`` (Wayland key event code) should auto-repeat."""
        key = self._keys.get(evdev_keycode + 8)
        return key.repeats if key is not None else False

    def lookup(
        self,
        evdev_keycode: int,
        group: int = 0,
        depressed: int = 0,
        latched: int = 0,
        locked: int = 0,
    ) -> KeyLookup:
        """Resolve a Wayland ``wl_keyboard.key`` code (adds 8 for XKB offset)."""
        return self.lookup_xkb(
            evdev_keycode + 8,
            group=group,
            depressed=depressed,
            latched=latched,
            locked=locked,
        )

    def lookup_xkb(
        self,
        xkb_keycode: int,
        group: int = 0,
        depressed: int = 0,
        latched: int = 0,
        locked: int = 0,
    ) -> KeyLookup:
        """Resolve an XKB keycode (evdev + 8), 0-based ``group`` and mod masks."""
        key = self._keys.get(xkb_keycode)
        if key is None or not key.groups:
            return KeyLookup(0, "", 0, 0, 0, None)

        num_g = len(key.groups)
        if key.group_wrap == "clamp":
            eff_group = max(0, min(group, num_g - 1))
        elif key.group_wrap == "redirect":
            eff_group = max(0, min(key.redirect_group - 1, num_g - 1))
        else:
            eff_group = group % num_g

        syms = key.groups[eff_group]
        if not syms:
            # Fall back to group 0 if a sparse intermediate group was empty.
            for g_idx, g_syms in enumerate(key.groups):
                if g_syms:
                    eff_group = g_idx
                    syms = g_syms
                    break
            else:
                return KeyLookup(0, "", eff_group, 0, 0, key.name)

        ktype = key.group_types[eff_group]
        effective_mods = depressed | latched | locked
        masked = effective_mods & ktype.mods_mask
        level = ktype.map.get(masked, 1)
        preserve = ktype.preserve.get(masked, 0)
        consumed = ktype.mods_mask & ~preserve

        idx = level - 1
        keysym = syms[idx] if 0 <= idx < len(syms) else 0
        if keysym != 0 and ((effective_mods & ~consumed) & MOD_LOCK):
            keysym = _keysym_to_upper(keysym)

        return KeyLookup(
            keysym=keysym,
            text=keysym_to_text(keysym),
            group=eff_group,
            level=level,
            consumed_mods=consumed,
            name=key.name,
        )
