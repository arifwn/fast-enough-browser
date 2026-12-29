"""``internalBinding('url')``: WHATWG URL parser, serializer, setters, IDNA
and ``application/x-www-form-urlencoded`` helpers.

Note: :mod:`fastenough.utils.url` currently exposes only ``resolve_url``
and ``document_base_url`` (over ``urllib.parse``), without WHATWG URL
parsing, state-override setters, host/IPv4/IPv6 parsing, UTS #46 IDNA, or
serialization, so those live here for now.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

SPECIAL_SCHEMES: dict[str, int | None] = {
    "ftp": 21,
    "file": None,
    "http": 80,
    "https": 443,
    "ws": 80,
    "wss": 443,
}

# Percent-encode sets (WHATWG URL Standard §1.3).
_C0_OR_GT_7E = frozenset((*range(0x20), *range(0x7F, 0x80)))
_FRAGMENT_EXTRA = frozenset(b' "<>`')
_QUERY_EXTRA = frozenset(b' "#<>')
_SPECIAL_QUERY_EXTRA = _QUERY_EXTRA | frozenset(b"'")
_PATH_EXTRA = _QUERY_EXTRA | frozenset(b"?`{}^")
_USERINFO_EXTRA = _PATH_EXTRA | frozenset(b"/:;=@[\\]|")
_COMPONENT_EXTRA = _USERINFO_EXTRA | frozenset(b"$%&+,")
_URLENCODED_EXTRA = _COMPONENT_EXTRA | frozenset(b"!'()~")

_FORBIDDEN_HOST = frozenset("\x00\t\n\r #/:<>?@[\\]^|")
_FORBIDDEN_DOMAIN = frozenset(
    (
        *(chr(c) for c in range(0x21)),
        "\x7f",
        "#",
        "%",
        "/",
        ":",
        "<",
        ">",
        "?",
        "@",
        "[",
        "\\",
        "]",
        "^",
        "|",
    )
)
_HEX_DIGITS = "0123456789ABCDEF"

# UTS #46 ignored code points (Default_Ignorable / non-Joiner ignorable in IDNA).
_IDNA_IGNORED = frozenset(
    (
        0x00AD,
        0x034F,
        0x180B,
        0x180C,
        0x180D,
        0x180F,
        0x200B,
        0x2060,
        0x2064,
        *range(0xFE00, 0xFE10),
        0xFEFF,
        *range(0xE0100, 0xE01F0),
    )
)
_IDNA_DISALLOWED = frozenset(
    (
        0x061C,
        0x115F,
        0x1160,
        0x17B4,
        0x17B5,
        0x180E,
        0x200E,
        0x200F,
        *range(0x202A, 0x202F),
        *range(0x2061, 0x2064),
        *range(0x2065, 0x2070),
        0x3164,
        0xFFA0,
        *range(0xFFF0, 0xFFFE),
        *range(0x1BCA0, 0x1BCA4),
        *range(0x1D173, 0x1D17B),
        *range(0xE0000, 0xE0100),
    )
)
_IDNA_DOTS = frozenset(("\u3002", "\uff0e", "\uff61"))

_TABS_OR_NEWLINES = re.compile(r"[\t\n\r]")


def _utf8_bytes(text: str) -> bytes:
    """WHATWG UTF-8 encode: paired surrogates combine, lone ones become U+FFFD."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return (
            text.encode("utf-16-le", "surrogatepass")
            .decode("utf-16-le", "replace")
            .encode("utf-8")
        )


def _percent_encode_byte(byte: int) -> str:
    return f"%{_HEX_DIGITS[byte >> 4]}{_HEX_DIGITS[byte & 0xF]}"


def _percent_encode_str(
    text: str, extra: frozenset[int], *, space_as_plus: bool = False
) -> str:
    raw = _utf8_bytes(text)
    out: list[str] = []
    for byte in raw:
        if space_as_plus and byte == 0x20:
            out.append("+")
        elif byte < 0x20 or byte > 0x7E or byte in extra:
            out.append(_percent_encode_byte(byte))
        else:
            out.append(chr(byte))
    return "".join(out)


def _percent_encode_after_encoding(
    text: str, extra: frozenset[int], *, space_as_plus: bool = False
) -> str:
    return _percent_encode_str(text, extra, space_as_plus=space_as_plus)


def _percent_decode_bytes(raw: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b == 0x25 and i + 2 < n:
            hi = raw[i + 1]
            lo = raw[i + 2]
            if _is_ascii_hex(hi) and _is_ascii_hex(lo):
                out.append(int(raw[i + 1 : i + 3], 16))
                i += 3
                continue
        out.append(b)
        i += 1
    return bytes(out)


def _percent_decode_str(text: str) -> bytes:
    return _percent_decode_bytes(_utf8_bytes(text))


def _is_ascii_hex(byte: int) -> bool:
    return (0x30 <= byte <= 0x39) or (0x41 <= byte <= 0x46) or (0x61 <= byte <= 0x66)


def _is_ascii_hex_char(ch: str) -> bool:
    o = ord(ch)
    return (0x30 <= o <= 0x39) or (0x41 <= o <= 0x46) or (0x61 <= o <= 0x66)


def _is_c0_or_space(ch: str) -> bool:
    return ord(ch) <= 0x20


def _is_noncharacter(cp: int) -> bool:
    return (0xFDD0 <= cp <= 0xFDEF) or (cp & 0xFFFE) == 0xFFFE


# ---------------------------------------------------------------------------
# UTS #46 IDNA (nontransitional)
# ---------------------------------------------------------------------------


def _map_idna_char(ch: str) -> str | None:
    cp = ord(ch)
    if cp < 0x80:
        if 0x41 <= cp <= 0x5A:
            return chr(cp + 32)
        return ch
    if 0xD800 <= cp <= 0xDFFF or _is_noncharacter(cp):
        return None
    if cp in _IDNA_IGNORED:
        return ""
    if cp in _IDNA_DISALLOWED:
        return None
    if ch in _IDNA_DOTS:
        return "."
    if cp == 0x00DF or cp == 0x03C2 or cp == 0x200C or cp == 0x200D:
        return ch
    if cp == 0x1E9E:
        return "\u00df"
    cat = unicodedata.category(ch)
    if cat in ("Cc", "Cs", "Co", "Cn", "Zs", "Zl", "Zp"):
        return None
    # UTS #46 CaseFolding + NFKC (nontransitional).
    nfkc = unicodedata.normalize("NFKC", ch)
    pieces: list[str] = []
    for c in nfkc:
        oc = ord(c)
        if oc == 0x00DF or oc == 0x03C2:
            pieces.append(c)
        elif oc == 0x1E9E:
            pieces.append("\u00df")
        else:
            pieces.append(c.casefold())
    folded = unicodedata.normalize("NFKC", "".join(pieces))
    for c in folded:
        occ = ord(c)
        if occ in _IDNA_IGNORED:
            continue
        if occ in _IDNA_DISALLOWED or _is_noncharacter(occ):
            return None
        if occ >= 0x80 and unicodedata.category(c) in (
            "Cc",
            "Cs",
            "Co",
            "Cn",
            "Zs",
            "Zl",
            "Zp",
        ):
            return None
    return "".join(c for c in folded if ord(c) not in _IDNA_IGNORED)


def _check_joiners(label: str) -> bool:
    for i, ch in enumerate(label):
        if ch == "\u200c":
            # ZWNJ: allowed if preceded by Virama (ccc == 9), or ContextJ Join_Type.
            if i > 0 and unicodedata.combining(label[i - 1]) == 9:
                continue
            return False
        if ch == "\u200d":
            if i > 0 and unicodedata.combining(label[i - 1]) == 9:
                continue
            return False
    return True


def _check_bidi(labels: list[str]) -> bool:
    # RFC 5893 Bidi rule: only applies if any label contains R, AL, or AN.
    has_rtl = False
    for label in labels:
        for ch in label:
            if unicodedata.bidirectional(ch) in ("R", "AL", "AN"):
                has_rtl = True
                break
        if has_rtl:
            break
    if not has_rtl:
        return True
    for label in labels:
        if not label:
            continue
        first_bidi = unicodedata.bidirectional(label[0])
        if first_bidi in ("R", "AL"):
            allowed_end = ("R", "AL", "EN", "AN")
            allowed_mid = ("R", "AL", "AN", "EN", "ES", "CS", "ET", "ON", "BN", "NSM")
            has_en = False
            has_an = False
            last_non_nsm = ""
            for ch in label:
                b = unicodedata.bidirectional(ch)
                if b not in allowed_mid:
                    return False
                if b == "EN":
                    has_en = True
                elif b == "AN":
                    has_an = True
                if b != "NSM":
                    last_non_nsm = b
            if has_en and has_an:
                return False
            if last_non_nsm not in allowed_end:
                return False
        elif first_bidi == "L":
            allowed_mid = ("L", "EN", "ES", "CS", "ET", "ON", "BN", "NSM")
            last_non_nsm = ""
            for ch in label:
                b = unicodedata.bidirectional(ch)
                if b not in allowed_mid:
                    return False
                if b != "NSM":
                    last_non_nsm = b
            if last_non_nsm not in ("L", "EN"):
                return False
        else:
            return False
    return True


def _uts46_process(
    domain: str, *, be_strict: bool = False
) -> tuple[list[str], bool] | None:
    mapped_parts: list[str] = []
    for ch in domain:
        mapped = _map_idna_char(ch)
        if mapped is None:
            return None
        mapped_parts.append(mapped)
    normalized = unicodedata.normalize("NFC", "".join(mapped_parts))
    labels = normalized.split(".")
    decoded_labels: list[str] = []
    for idx, label in enumerate(labels):
        if label.startswith("xn--"):
            if not label.isascii():
                return None
            raw_puny = label[4:].encode("ascii")
            if not raw_puny:
                if be_strict:
                    return None
                decoded_labels.append(label)
                continue
            try:
                decoded = raw_puny.decode("punycode")
            except UnicodeError:
                if be_strict:
                    return None
                decoded_labels.append(label)
                continue
            if decoded != unicodedata.normalize("NFC", decoded):
                if be_strict:
                    return None
                decoded_labels.append(label)
                continue
            # Check valid characters in decoded label.
            valid = True
            for ch in decoded:
                m = _map_idna_char(ch)
                if m is None or m != ch:
                    valid = False
                    break
            if not valid or (
                decoded and unicodedata.category(decoded[0]).startswith("M")
            ):
                if be_strict:
                    return None
                decoded_labels.append(label)
                continue
            labels[idx] = label
            decoded_labels.append(decoded)
        else:
            if label and unicodedata.category(label[0]).startswith("M"):
                return None
            if not _check_joiners(label):
                return None
            if be_strict and (
                len(label) > 63
                or (len(label) >= 4 and label[2:4] == "--")
                or label.startswith("-")
                or label.endswith("-")
            ):
                return None
            decoded_labels.append(label)
    if not _check_bidi(decoded_labels):
        return None
    if be_strict:
        for d in decoded_labels:
            for ch in d:
                if (
                    ord(ch) <= 0x2C
                    or ord(ch) == 0x2F
                    or 0x3A <= ord(ch) <= 0x40
                    or 0x5B <= ord(ch) <= 0x60
                    or 0x7B <= ord(ch) <= 0x7F
                ):
                    return None
    return decoded_labels, True


def domain_to_ascii(domain: str, *, be_strict: bool = False) -> str | None:
    """WHATWG domain to ASCII (UTS #46 nontransitional)."""
    processed = _uts46_process(domain, be_strict=be_strict)
    if processed is None:
        return None
    decoded_labels, _ = processed
    ascii_labels: list[str] = []
    for label in decoded_labels:
        if label.isascii():
            ascii_labels.append(label)
        else:
            try:
                encoded = label.encode("punycode").decode("ascii")
            except UnicodeError:
                return None
            ascii_labels.append(f"xn--{encoded}")
    result = ".".join(ascii_labels)
    if not result:
        return None
    if be_strict and len(result) > 253:
        return None
    return result


def domain_to_unicode(domain: str, *, be_strict: bool = False) -> str:
    """WHATWG domain to Unicode (UTS #46 nontransitional)."""
    processed = _uts46_process(domain, be_strict=be_strict)
    if processed is None:
        return ""
    decoded_labels, _ = processed
    return ".".join(decoded_labels)


# ---------------------------------------------------------------------------
# Host parsing & serialization (WHATWG URL Standard §3)
# ---------------------------------------------------------------------------


def _parse_ipv6(input_str: str) -> list[int] | None:
    address = [0] * 8
    piece_index = 0
    compress: int | None = None
    pointer = 0
    n = len(input_str)

    if pointer < n and input_str[pointer] == ":":
        if pointer + 1 >= n or input_str[pointer + 1] != ":":
            return None
        pointer += 2
        piece_index += 1
        compress = piece_index

    while pointer < n:
        if piece_index == 8:
            return None
        if input_str[pointer] == ":":
            if compress is not None:
                return None
            pointer += 1
            piece_index += 1
            compress = piece_index
            continue
        value = 0
        length = 0
        while length < 4 and pointer < n and _is_ascii_hex_char(input_str[pointer]):
            value = value * 16 + int(input_str[pointer], 16)
            pointer += 1
            length += 1
        if pointer < n and input_str[pointer] == ".":
            if length == 0:
                return None
            pointer -= length
            if piece_index > 6:
                return None
            numbers_seen = 0
            while pointer < n:
                ipv4_piece: int | None = None
                if numbers_seen > 0:
                    if input_str[pointer] == "." and numbers_seen < 4:
                        pointer += 1
                    else:
                        return None
                if pointer >= n or not ("0" <= input_str[pointer] <= "9"):
                    return None
                while pointer < n and ("0" <= input_str[pointer] <= "9"):
                    number = ord(input_str[pointer]) - 0x30
                    if ipv4_piece is None:
                        ipv4_piece = number
                    elif ipv4_piece == 0:
                        return None
                    else:
                        ipv4_piece = ipv4_piece * 10 + number
                    if ipv4_piece > 255:
                        return None
                    pointer += 1
                assert ipv4_piece is not None
                address[piece_index] = address[piece_index] * 256 + ipv4_piece
                numbers_seen += 1
                if numbers_seen == 2 or numbers_seen == 4:
                    piece_index += 1
            if numbers_seen != 4:
                return None
            break
        elif pointer < n and input_str[pointer] == ":":
            pointer += 1
            if pointer >= n:
                return None
        elif pointer < n:
            return None
        address[piece_index] = value
        piece_index += 1

    if compress is not None:
        swaps = piece_index - compress
        piece_index = 7
        while piece_index != 0 and swaps > 0:
            address[piece_index], address[compress + swaps - 1] = (
                address[compress + swaps - 1],
                address[piece_index],
            )
            piece_index -= 1
            swaps -= 1
    elif piece_index != 8:
        return None
    return address


def _serialize_ipv6(address: list[int]) -> str:
    # Find longest run of >1 zeros.
    compress: int | None = None
    longest = 1
    cur_start: int | None = None
    cur_len = 0
    for i, piece in enumerate(address):
        if piece == 0:
            if cur_start is None:
                cur_start = i
                cur_len = 1
            else:
                cur_len += 1
            if cur_len > longest:
                longest = cur_len
                compress = cur_start
        else:
            cur_start = None
            cur_len = 0

    out: list[str] = []
    ignore0 = False
    for piece_index in range(8):
        if ignore0 and address[piece_index] == 0:
            continue
        if ignore0:
            ignore0 = False
        if compress == piece_index:
            out.append("::" if piece_index == 0 else ":")
            ignore0 = True
            continue
        out.append(format(address[piece_index], "x"))
        if piece_index != 7:
            out.append(":")
    return "".join(out)


def _parse_ipv4_number(part: str) -> tuple[int, bool] | None:
    if not part:
        return None
    r = 10
    validation_error = False
    if len(part) >= 2 and part[0] == "0" and part[1] in ("x", "X"):
        validation_error = True
        part = part[2:]
        r = 16
    elif len(part) >= 2 and part[0] == "0":
        validation_error = True
        part = part[1:]
        r = 8
    if not part:
        return 0, validation_error
    valid_chars = (
        "01234567"
        if r == 8
        else ("0123456789" if r == 10 else "0123456789abcdefABCDEF")
    )
    for ch in part:
        if ch not in valid_chars:
            return None
    return int(part, r), validation_error


def _parse_ipv4(input_str: str) -> int | None:
    parts = input_str.split(".")
    if parts[-1] == "" and len(parts) > 1:
        parts.pop()
    if len(parts) > 4:
        return None
    numbers: list[int] = []
    for part in parts:
        parsed = _parse_ipv4_number(part)
        if parsed is None:
            return None
        numbers.append(parsed[0])
    for n in numbers[:-1]:
        if n > 255:
            return None
    if numbers[-1] >= 256 ** (5 - len(numbers)):
        return None
    ipv4 = numbers.pop()
    for counter, n in enumerate(numbers):
        ipv4 += n * (256 ** (3 - counter))
    return ipv4


def _serialize_ipv4(address: int) -> str:
    n = address
    parts: list[str] = []
    for _ in range(4):
        parts.append(str(n % 256))
        n //= 256
    parts.reverse()
    return ".".join(parts)


def _ends_in_a_number(input_str: str) -> bool:
    parts = input_str.split(".")
    if parts[-1] == "":
        if len(parts) == 1:
            return False
        parts.pop()
    last = parts[-1]
    if last and last.isdigit():
        return True
    return _parse_ipv4_number(last) is not None


def _parse_opaque_host(input_str: str) -> str | None:
    for ch in input_str:
        if ch in _FORBIDDEN_HOST:
            return None
    return _percent_encode_str(input_str, _C0_OR_GT_7E)


def _parse_host(input_str: str, *, is_opaque: bool = False) -> tuple[str, Any] | None:
    """Return ``(kind, value)`` where kind is ``'domain'|'ipv4'|'ipv6'|'opaque'``."""
    if input_str.startswith("["):
        if not input_str.endswith("]"):
            return None
        ipv6 = _parse_ipv6(input_str[1:-1])
        if ipv6 is None:
            return None
        return ("ipv6", ipv6)
    if is_opaque:
        opaque = _parse_opaque_host(input_str)
        if opaque is None:
            return None
        return ("opaque", opaque)
    assert input_str != ""
    domain = _percent_decode_str(input_str).decode("utf-8", "replace")
    ascii_domain = domain_to_ascii(domain, be_strict=False)
    if ascii_domain is None:
        return None
    for ch in ascii_domain:
        if ch in _FORBIDDEN_DOMAIN:
            return None
    if _ends_in_a_number(ascii_domain):
        ipv4 = _parse_ipv4(ascii_domain)
        if ipv4 is None:
            return None
        return ("ipv4", ipv4)
    return ("domain", ascii_domain)


def _serialize_host(host: tuple[str, Any] | None) -> str:
    if host is None:
        return ""
    kind, value = host
    if kind == "ipv4":
        return _serialize_ipv4(value)
    if kind == "ipv6":
        return f"[{_serialize_ipv6(value)}]"
    return str(value)


# ---------------------------------------------------------------------------
# URL Record & Basic URL Parser (§4)
# ---------------------------------------------------------------------------


def _starts_with_windows_drive_letter(input_str: str, pos: int) -> bool:
    rem = input_str[pos:]
    if len(rem) < 2:
        return False
    if not (rem[0].isascii() and rem[0].isalpha()) or rem[1] not in (":", "|"):
        return False
    if len(rem) == 2:
        return True
    return rem[2] in ("/", "\\", "?", "#")


def _is_windows_drive_letter(seg: str) -> bool:
    return (
        len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] in (":", "|")
    )


def _is_normalized_windows_drive_letter(seg: str) -> bool:
    return len(seg) == 2 and seg[0].isascii() and seg[0].isalpha() and seg[1] == ":"


def _is_single_dot_segment(seg: str) -> bool:
    return seg == "." or seg.lower() == "%2e"


def _is_double_dot_segment(seg: str) -> bool:
    lower = seg.lower()
    return lower in ("..", "%2e.", ".%2e", "%2e%2e")


@dataclass(slots=True)
class URLRecord:
    scheme: str = ""
    username: str = ""
    password: str = ""
    host: tuple[str, Any] | None = None
    port: int | None = None
    path: list[str] | str = field(default_factory=list)
    query: str | None = None
    fragment: str | None = None

    def copy(self) -> URLRecord:
        path_copy = self.path.copy() if isinstance(self.path, list) else self.path
        return URLRecord(
            scheme=self.scheme,
            username=self.username,
            password=self.password,
            host=self.host,
            port=self.port,
            path=path_copy,
            query=self.query,
            fragment=self.fragment,
        )

    @property
    def has_opaque_path(self) -> bool:
        return isinstance(self.path, str)

    @property
    def is_special(self) -> bool:
        return self.scheme in SPECIAL_SCHEMES

    @property
    def cannot_have_username_password_port(self) -> bool:
        return self.host is None or self.host == ("opaque", "") or self.scheme == "file"

    def shorten_path(self) -> None:
        assert isinstance(self.path, list)
        if (
            self.scheme == "file"
            and len(self.path) == 1
            and _is_normalized_windows_drive_letter(self.path[0])
        ):
            return
        if self.path:
            self.path.pop()

    def serialize(self, *, exclude_fragment: bool = False) -> str:
        out: list[str] = [self.scheme, ":"]
        if self.host is not None:
            out.append("//")
            if self.username or self.password:
                out.append(self.username)
                if self.password:
                    out.append(":")
                    out.append(self.password)
                out.append("@")
            out.append(_serialize_host(self.host))
            if self.port is not None:
                out.append(f":{self.port}")
        if (
            self.host is None
            and not self.has_opaque_path
            and len(self.path) > 1
            and self.path[0] == ""
        ):
            out.append("/.")
        out.append(self.serialize_path())
        if self.query is not None:
            out.append("?")
            out.append(self.query)
        if not exclude_fragment and self.fragment is not None:
            out.append("#")
            out.append(self.fragment)
        return "".join(out)

    def serialize_path(self) -> str:
        if isinstance(self.path, str):
            return self.path
        return "".join(f"/{seg}" for seg in self.path)

    def origin(self) -> str:
        if self.scheme == "blob":
            parsed = basic_parse_url(self.serialize_path())
            if parsed is not None and parsed.scheme in ("http", "https", "file"):
                if parsed.scheme != "file":
                    return _serialize_tuple_origin(parsed)
                return "null"
            return "null"
        if self.scheme in ("ftp", "http", "https", "ws", "wss"):
            return _serialize_tuple_origin(self)
        return "null"

    def to_tuple(self) -> tuple[str, str, str, str, str, str, str, str, str, str, str]:
        href = self.serialize()
        origin = self.origin()
        protocol = f"{self.scheme}:"
        username = self.username
        password = self.password
        hostname = _serialize_host(self.host)
        if self.port is not None:
            host = f"{hostname}:{self.port}"
            port = str(self.port)
        else:
            host = hostname
            port = ""
        pathname = self.serialize_path()
        search = f"?{self.query}" if self.query else ""
        hash_ = f"#{self.fragment}" if self.fragment else ""
        return (
            href,
            origin,
            protocol,
            username,
            password,
            host,
            hostname,
            port,
            pathname,
            search,
            hash_,
        )


def _serialize_tuple_origin(url: URLRecord) -> str:
    default_port = SPECIAL_SCHEMES.get(url.scheme)
    port_part = (
        f":{url.port}" if url.port is not None and url.port != default_port else ""
    )
    return f"{url.scheme}://{_serialize_host(url.host)}{port_part}"


def basic_parse_url(
    input_str: str,
    base: URLRecord | None = None,
    url: URLRecord | None = None,
    state_override: str | None = None,
) -> URLRecord | None:
    if url is None:
        url = URLRecord()
        # Strip leading/trailing C0 control or space.
        start = 0
        end = len(input_str)
        while start < end and _is_c0_or_space(input_str[start]):
            start += 1
        while end > start and _is_c0_or_space(input_str[end - 1]):
            end -= 1
        input_str = input_str[start:end]

    # Remove all ASCII tab or newline.
    if "\t" in input_str or "\n" in input_str or "\r" in input_str:
        input_str = _TABS_OR_NEWLINES.sub("", input_str)

    state = state_override if state_override is not None else "scheme start"
    buffer = ""
    at_sign_seen = False
    inside_brackets = False
    password_token_seen = False
    pointer = 0
    n = len(input_str)

    def char_at(idx: int) -> str | None:
        return input_str[idx] if 0 <= idx < n else None

    while True:
        c = char_at(pointer)

        if state == "scheme start":
            if c is not None and c.isascii() and c.isalpha():
                buffer += c.lower()
                state = "scheme"
            elif state_override is None:
                state = "no scheme"
                pointer -= 1
            else:
                return None

        elif state == "scheme":
            if c is not None and (
                (c.isascii() and c.isalnum()) or c in ("+", "-", ".")
            ):
                buffer += c.lower()
            elif c == ":":
                if state_override is not None:
                    if url.is_special != (buffer in SPECIAL_SCHEMES):
                        return url
                    if (buffer == "file") and (
                        url.username or url.password or url.port is not None
                    ):
                        return url
                    if url.scheme == "file" and url.host == ("opaque", ""):
                        return url
                url.scheme = buffer
                if state_override is not None:
                    if url.port == SPECIAL_SCHEMES.get(url.scheme):
                        url.port = None
                    return url
                buffer = ""
                if url.scheme == "file":
                    state = "file"
                elif url.is_special and base is not None and base.scheme == url.scheme:
                    state = "special relative or authority"
                elif url.is_special:
                    state = "special authority slashes"
                elif char_at(pointer + 1) == "/":
                    state = "path or authority"
                    pointer += 1
                else:
                    url.path = ""
                    state = "opaque path"
            elif state_override is None:
                buffer = ""
                state = "no scheme"
                pointer = -1
            else:
                return None

        elif state == "no scheme":
            if base is None or (base.has_opaque_path and c != "#"):
                return None
            if base.has_opaque_path and c == "#":
                url.scheme = base.scheme
                url.path = base.path
                url.query = base.query
                url.fragment = ""
                state = "fragment"
            elif base.scheme != "file":
                state = "relative"
                pointer -= 1
            else:
                state = "file"
                pointer -= 1

        elif state == "special relative or authority":
            if c == "/" and char_at(pointer + 1) == "/":
                state = "special authority ignore slashes"
                pointer += 1
            else:
                state = "relative"
                pointer -= 1

        elif state == "path or authority":
            if c == "/":
                state = "authority"
            else:
                state = "path"
                pointer -= 1

        elif state == "relative":
            assert base is not None
            assert base.scheme != "file"
            url.scheme = base.scheme
            if c == "/" or (url.is_special and c == "\\"):
                state = "relative slash"
            else:
                url.username = base.username
                url.password = base.password
                url.host = base.host
                url.port = base.port
                url.path = (
                    base.path.copy() if isinstance(base.path, list) else base.path
                )
                url.query = base.query
                if c == "?":
                    url.query = ""
                    state = "query"
                elif c == "#":
                    url.fragment = ""
                    state = "fragment"
                elif c is not None:
                    url.query = None
                    url.shorten_path()
                    state = "path"
                    pointer -= 1

        elif state == "relative slash":
            if url.is_special and c in ("/", "\\"):
                state = "special authority ignore slashes"
            elif c == "/":
                state = "authority"
            else:
                assert base is not None
                url.username = base.username
                url.password = base.password
                url.host = base.host
                url.port = base.port
                state = "path"
                pointer -= 1

        elif state == "special authority slashes":
            if c == "/" and char_at(pointer + 1) == "/":
                state = "special authority ignore slashes"
                pointer += 1
            else:
                state = "special authority ignore slashes"
                pointer -= 1

        elif state == "special authority ignore slashes":
            if c not in ("/", "\\"):
                state = "authority"
                pointer -= 1

        elif state == "authority":
            if c == "@":
                if at_sign_seen:
                    buffer = f"%40{buffer}"
                at_sign_seen = True
                for ch in buffer:
                    if ch == ":" and not password_token_seen:
                        password_token_seen = True
                        continue
                    encoded = _percent_encode_str(ch, _USERINFO_EXTRA)
                    if password_token_seen:
                        url.password += encoded
                    else:
                        url.username += encoded
                buffer = ""
            elif c is None or c in ("/", "?", "#") or (url.is_special and c == "\\"):
                if at_sign_seen and buffer == "":
                    return None
                pointer -= len(buffer) + 1
                buffer = ""
                state = "host"
            else:
                buffer += c

        elif state in ("host", "hostname"):
            if state_override is not None and url.scheme == "file":
                pointer -= 1
                state = "file host"
            elif c == ":" and not inside_brackets:
                if buffer == "":
                    return None
                if state_override == "hostname":
                    return None
                host = _parse_host(buffer, is_opaque=not url.is_special)
                if host is None:
                    return None
                url.host = host
                buffer = ""
                state = "port"
            elif c is None or c in ("/", "?", "#") or (url.is_special and c == "\\"):
                pointer -= 1
                if url.is_special and buffer == "":
                    return None
                if (
                    state_override is not None
                    and buffer == ""
                    and (url.username or url.password or url.port is not None)
                ):
                    return None
                host = _parse_host(buffer, is_opaque=not url.is_special)
                if host is None:
                    return None
                url.host = host
                buffer = ""
                state = "path start"
                if state_override is not None:
                    return url
            else:
                if c == "[":
                    inside_brackets = True
                elif c == "]":
                    inside_brackets = False
                buffer += c

        elif state == "port":
            if c is not None and c.isascii() and c.isdigit():
                buffer += c
            elif (
                c is None
                or c in ("/", "?", "#")
                or (url.is_special and c == "\\")
                or state_override is not None
            ):
                if buffer != "":
                    port = int(buffer)
                    if port > 65535:
                        return None
                    url.port = None if SPECIAL_SCHEMES.get(url.scheme) == port else port
                    buffer = ""
                    if state_override is not None:
                        return url
                if state_override is not None:
                    return None
                state = "path start"
                pointer -= 1
            else:
                return None

        elif state == "file":
            url.scheme = "file"
            url.host = ("opaque", "")
            if c in ("/", "\\"):
                state = "file slash"
            elif base is not None and base.scheme == "file":
                url.host = base.host
                url.path = (
                    base.path.copy() if isinstance(base.path, list) else base.path
                )
                url.query = base.query
                if c == "?":
                    url.query = ""
                    state = "query"
                elif c == "#":
                    url.fragment = ""
                    state = "fragment"
                elif c is not None:
                    url.query = None
                    if not _starts_with_windows_drive_letter(input_str, pointer):
                        url.shorten_path()
                    else:
                        url.path = []
                    state = "path"
                    pointer -= 1
            else:
                state = "path"
                pointer -= 1

        elif state == "file slash":
            if c in ("/", "\\"):
                state = "file host"
            else:
                if base is not None and base.scheme == "file":
                    url.host = base.host
                    if (
                        not _starts_with_windows_drive_letter(input_str, pointer)
                        and isinstance(base.path, list)
                        and base.path
                        and _is_normalized_windows_drive_letter(base.path[0])
                    ):
                        assert isinstance(url.path, list)
                        url.path.append(base.path[0])
                state = "path"
                pointer -= 1

        elif state == "file host":
            if c is None or c in ("/", "\\", "?", "#"):
                pointer -= 1
                if state_override is None and _is_windows_drive_letter(buffer):
                    state = "path"
                elif buffer == "":
                    url.host = ("opaque", "")
                    if state_override is not None:
                        return url
                    state = "path start"
                else:
                    host = _parse_host(buffer, is_opaque=not url.is_special)
                    if host is None:
                        return None
                    if host == ("domain", "localhost"):
                        host = ("opaque", "")
                    url.host = host
                    if state_override is not None:
                        return url
                    buffer = ""
                    state = "path start"
            else:
                buffer += c

        elif state == "path start":
            if url.is_special:
                state = "path"
                if c not in ("/", "\\"):
                    pointer -= 1
            elif state_override is None and c == "?":
                url.query = ""
                state = "query"
            elif state_override is None and c == "#":
                url.fragment = ""
                state = "fragment"
            elif c is not None:
                state = "path"
                if c != "/":
                    pointer -= 1
            elif state_override is not None and url.host is None:
                assert isinstance(url.path, list)
                url.path.append("")

        elif state == "path":
            if (
                c is None
                or c == "/"
                or (url.is_special and c == "\\")
                or (state_override is None and c in ("?", "#"))
            ):
                if _is_double_dot_segment(buffer):
                    url.shorten_path()
                    if c != "/" and not (url.is_special and c == "\\"):
                        assert isinstance(url.path, list)
                        url.path.append("")
                elif (
                    _is_single_dot_segment(buffer)
                    and c != "/"
                    and not (url.is_special and c == "\\")
                ):
                    assert isinstance(url.path, list)
                    url.path.append("")
                elif not _is_single_dot_segment(buffer):
                    assert isinstance(url.path, list)
                    if (
                        url.scheme == "file"
                        and not url.path
                        and _is_windows_drive_letter(buffer)
                    ):
                        buffer = f"{buffer[0]}:"
                    url.path.append(buffer)
                buffer = ""
                if c == "?":
                    url.query = ""
                    state = "query"
                elif c == "#":
                    url.fragment = ""
                    state = "fragment"
            else:
                buffer += _percent_encode_str(c, _PATH_EXTRA)

        elif state == "opaque path":
            if c == "?":
                url.query = ""
                state = "query"
            elif c == "#":
                url.fragment = ""
                state = "fragment"
            elif c == " ":
                nxt = char_at(pointer + 1)
                if nxt in ("?", "#"):
                    url.path = f"{url.path}%20"
                else:
                    url.path = f"{url.path} "
            elif c is not None:
                url.path = f"{url.path}{_percent_encode_str(c, _C0_OR_GT_7E)}"

        elif state == "query":
            if state_override is None and c == "#":
                url.fragment = ""
                state = "fragment"
            elif c is not None:
                buffer += c
            if c is None or (state_override is None and c == "#"):
                extra = _SPECIAL_QUERY_EXTRA if url.is_special else _QUERY_EXTRA
                assert url.query is not None
                url.query += _percent_encode_after_encoding(buffer, extra)
                buffer = ""

        elif state == "fragment" and c is not None:
            assert url.fragment is not None
            url.fragment += _percent_encode_str(c, _FRAGMENT_EXTRA)

        pointer += 1
        if pointer > n:
            break

    return url


# ---------------------------------------------------------------------------
# application/x-www-form-urlencoded (§5)
# ---------------------------------------------------------------------------


def parse_urlencoded(input_str: str) -> list[tuple[str, str]]:
    if not input_str:
        return []
    raw = _utf8_bytes(input_str)
    output: list[tuple[str, str]] = []
    for bytes_seq in raw.split(b"&"):
        if not bytes_seq:
            continue
        if b"=" in bytes_seq:
            name_b, _, value_b = bytes_seq.partition(b"=")
        else:
            name_b, value_b = bytes_seq, b""
        name_b = name_b.replace(b"+", b" ")
        value_b = value_b.replace(b"+", b" ")
        name_str = _percent_decode_bytes(name_b).decode("utf-8", "replace")
        value_str = _percent_decode_bytes(value_b).decode("utf-8", "replace")
        output.append((name_str, value_str))
    return output


def serialize_urlencoded(tuples: list[tuple[str, str]]) -> str:
    parts: list[str] = []
    for name, value in tuples:
        enc_name = _percent_encode_str(name, _URLENCODED_EXTRA, space_as_plus=True)
        enc_value = _percent_encode_str(value, _URLENCODED_EXTRA, space_as_plus=True)
        parts.append(f"{enc_name}={enc_value}")
    return "&".join(parts)


# ---------------------------------------------------------------------------
# Binding entry point
# ---------------------------------------------------------------------------


def _setter_update(record: URLRecord, prop: str, value: str) -> bool:
    if prop == "href":
        parsed = basic_parse_url(value)
        if parsed is None:
            return False
        record.scheme = parsed.scheme
        record.username = parsed.username
        record.password = parsed.password
        record.host = parsed.host
        record.port = parsed.port
        record.path = parsed.path
        record.query = parsed.query
        record.fragment = parsed.fragment
        return True

    if prop == "protocol":
        basic_parse_url(f"{value}:", url=record, state_override="scheme start")
        return True

    if prop == "username":
        if record.cannot_have_username_password_port:
            return True
        record.username = "".join(
            _percent_encode_str(ch, _USERINFO_EXTRA) for ch in value
        )
        return True

    if prop == "password":
        if record.cannot_have_username_password_port:
            return True
        record.password = "".join(
            _percent_encode_str(ch, _USERINFO_EXTRA) for ch in value
        )
        return True

    if prop == "host":
        if record.has_opaque_path:
            return True
        basic_parse_url(value, url=record, state_override="host")
        return True

    if prop == "hostname":
        if record.has_opaque_path:
            return True
        basic_parse_url(value, url=record, state_override="hostname")
        return True

    if prop == "port":
        if record.cannot_have_username_password_port:
            return True
        if value == "":
            record.port = None
        else:
            basic_parse_url(value, url=record, state_override="port")
        return True

    if prop == "pathname":
        if record.has_opaque_path:
            return True
        record.path = []
        basic_parse_url(value, url=record, state_override="path start")
        return True

    if prop == "search":
        if value == "":
            record.query = None
            return True
        trimmed = value.removeprefix("?")
        record.query = ""
        basic_parse_url(trimmed, url=record, state_override="query")
        return True

    if prop == "searchRaw":
        record.query = None if value == "" else value
        return True

    if prop == "hash":
        if value == "":
            record.fragment = None
            return True
        trimmed = value.removeprefix("#")
        record.fragment = ""
        basic_parse_url(trimmed, url=record, state_override="fragment")
        return True

    return True


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    make_array = realm.evaluate_script("(...items) => items")

    def _pack_record(record: URLRecord) -> js.Object:
        return realm.call(make_array, None, *record.to_tuple())

    def parse(input_val: Any, base_val: Any = js.Undefined) -> Any:
        input_str = str(input_val)
        base_record: URLRecord | None = None
        if base_val is not None and base_val is not js.Undefined:
            base_record = basic_parse_url(str(base_val))
            if base_record is None:
                return js.Null
        record = basic_parse_url(input_str, base=base_record)
        if record is None:
            return js.Null

        def update(prop: Any, val: Any) -> Any:
            ok = _setter_update(record, str(prop), str(val))
            if not ok:
                return js.Null
            return _pack_record(record)

        return realm.call(
            make_array,
            None,
            realm.host_function(update, "updateURL", 2),
            *record.to_tuple(),
        )

    def can_parse(input_val: Any, base_val: Any = js.Undefined) -> bool:
        base_record: URLRecord | None = None
        if base_val is not None and base_val is not js.Undefined:
            base_record = basic_parse_url(str(base_val))
            if base_record is None:
                return False
        return basic_parse_url(str(input_val), base=base_record) is not None

    def domain_to_ascii_fn(domain_val: Any) -> str:
        # Node's domainToASCII parses using the WHATWG hostname parser on http.
        domain = str(domain_val)
        if domain == "":
            return ""
        record = URLRecord(scheme="http")
        parsed = basic_parse_url(domain, url=record, state_override="hostname")
        if parsed is None or parsed.host is None:
            return ""
        return _serialize_host(parsed.host)

    def domain_to_unicode_fn(domain_val: Any) -> str:
        ascii_host = domain_to_ascii_fn(domain_val)
        if not ascii_host:
            return ""
        return domain_to_unicode(ascii_host)

    def parse_search_params(input_val: Any) -> js.Object:
        pairs = parse_urlencoded(str(input_val))
        flat: list[str] = []
        for k, v in pairs:
            flat.append(k)
            flat.append(v)
        return realm.call(make_array, None, *flat)

    def serialize_search_params(flat_pairs: Any) -> str:
        length = int(flat_pairs.get("length"))
        pairs: list[tuple[str, str]] = []
        for i in range(0, length, 2):
            pairs.append((str(flat_pairs.get(str(i))), str(flat_pairs.get(str(i + 1)))))
        return serialize_urlencoded(pairs)

    def to_file_url_buffer(url_href: Any) -> js.Object:
        # Decode percent-encoded UTF-8 pathname bytes as raw bytes for fileURLToPathBuffer.
        record = basic_parse_url(str(url_href))
        assert record is not None
        raw = _percent_decode_str(record.serialize_path())
        return realm.create_array_buffer(raw)

    def encode_fs_path(path_str: Any) -> str:
        # Encode OS path bytes to percent-encoded UTF-8 for pathToFileURL.
        raw = os.fsencode(str(path_str))
        # Path percent-encode set + '%' and '?' and '#' (since pathToFileURL escapes those too).
        out: list[str] = []
        for b in raw:
            if b < 0x20 or b > 0x7E or b in _PATH_EXTRA or b == 0x25:
                out.append(_percent_encode_byte(b))
            else:
                out.append(chr(b))
        return "".join(out)

    def is_detached_buffer(buf: Any) -> bool:
        if not isinstance(buf, js.Object):
            return False
        try:
            return realm.is_detached_buffer(buf)
        except TypeError:
            return False

    def clone_array_buffer(buf: Any) -> js.Object:
        view = realm.buffer_view(buf)
        resizable = bool(buf.get("resizable"))
        max_len = int(buf.get("maxByteLength")) if resizable else None
        return realm.create_array_buffer(bytes(view), max_byte_length=max_len)

    def detach_array_buffer(buf: Any) -> None:
        realm.detach_array_buffer(buf)

    binding.set("parse", realm.host_function(parse, "parse", 2))
    binding.set("canParse", realm.host_function(can_parse, "canParse", 2))
    binding.set(
        "domainToASCII", realm.host_function(domain_to_ascii_fn, "domainToASCII", 1)
    )
    binding.set(
        "domainToUnicode",
        realm.host_function(domain_to_unicode_fn, "domainToUnicode", 1),
    )
    binding.set(
        "parseSearchParams",
        realm.host_function(parse_search_params, "parseSearchParams", 1),
    )
    binding.set(
        "serializeSearchParams",
        realm.host_function(serialize_search_params, "serializeSearchParams", 1),
    )
    binding.set(
        "toFileURLBuffer", realm.host_function(to_file_url_buffer, "toFileURLBuffer", 1)
    )
    binding.set("encodeFsPath", realm.host_function(encode_fs_path, "encodeFsPath", 1))
    binding.set(
        "isDetachedBuffer",
        realm.host_function(is_detached_buffer, "isDetachedBuffer", 1),
    )
    binding.set(
        "cloneArrayBuffer",
        realm.host_function(clone_array_buffer, "cloneArrayBuffer", 1),
    )
    binding.set(
        "detachArrayBuffer",
        realm.host_function(detach_array_buffer, "detachArrayBuffer", 1),
    )
    return binding
