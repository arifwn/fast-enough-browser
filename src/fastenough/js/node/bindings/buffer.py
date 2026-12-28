"""``internalBinding('buffer')``: fast byte-level encoding, decoding, search,
fill, compare and swap operations on ``ArrayBuffer`` and typed array views.
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_ASCII_MASK = bytes(i & 0x7F for i in range(256))
_HEX_PREFIX_RE = re.compile(r"^(?:[0-9a-fA-F]{2})*")
_B64_URL_XLAT = str.maketrans("-_", "+/")

# Decoding table for Node's forgiving base64/base64url parser:
# -1 = ignore, -2 = '=' (stop), 0..63 = 6-bit digit.
_B64_TABLE = [-1] * 128
for _idx, _ch in enumerate(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
):
    _B64_TABLE[ord(_ch)] = _idx
_B64_TABLE[ord("-")] = 62
_B64_TABLE[ord("_")] = 63
_B64_TABLE[ord("=")] = -2


def _encode_utf8(text: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        cleaned = "".join(
            "\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text
        )
        return cleaned.encode("utf-8")


def _encode_latin1(text: str) -> bytes:
    if text.isascii():
        return text.encode("ascii")
    return text.encode("utf-16-le", "surrogatepass")[::2]


def _decode_base64_forgiving(text: str) -> bytes:
    # Fast path when text is clean padded/unpadded base64 or base64url.
    if text.isascii() and "=" not in text.rstrip("="):
        stripped = text.rstrip("=")
        if len(stripped) % 4 != 1:
            candidate = stripped.translate(_B64_URL_XLAT)
            pad = (-len(candidate)) % 4
            try:
                return base64.b64decode(candidate + ("=" * pad), validate=True)
            except binascii.Error:
                pass

    out = bytearray()
    acc = 0
    bits = 0
    for ch in text:
        code = ord(ch)
        if code >= 128:
            continue
        val = _B64_TABLE[code]
        if val == -2:
            break
        if val == -1:
            continue
        acc = (acc << 6) | val
        bits += 6
        if bits >= 8:
            bits -= 8
            out.append((acc >> bits) & 0xFF)
    return bytes(out)


def _encode_bytes(text: str, encoding: str) -> bytes:
    if encoding == "utf8":
        return _encode_utf8(text)
    if encoding in ("latin1", "ascii"):
        return _encode_latin1(text)
    if encoding == "utf16le":
        return text.encode("utf-16-le", "surrogatepass")
    if encoding == "hex":
        match = _HEX_PREFIX_RE.match(text)
        return bytes.fromhex(match.group(0)) if match else b""
    if encoding in ("base64", "base64url"):
        return _decode_base64_forgiving(text)
    raise js.TypeError(f"Unknown encoding: {encoding}")


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")

    def encode(text: Any, encoding: Any) -> js.Object:
        return realm.create_array_buffer(_encode_bytes(str(text), str(encoding)))

    def decode(buf: Any, start: Any, end: Any, encoding: Any) -> str:
        raw = bytes(realm.buffer_view(buf)[int(start) : int(end)])
        enc = str(encoding)
        if enc == "utf8":
            return raw.decode("utf-8", "replace")
        if enc == "latin1":
            return raw.decode("latin-1")
        if enc == "ascii":
            return raw.translate(_ASCII_MASK).decode("ascii")
        if enc == "utf16le":
            usable = len(raw) - (len(raw) & 1)
            return raw[:usable].decode("utf-16-le", "surrogatepass")
        if enc == "hex":
            return raw.hex()
        if enc == "base64":
            return base64.b64encode(raw).decode("ascii")
        if enc == "base64url":
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        raise js.TypeError(f"Unknown encoding: {enc}")

    def byte_length_utf8(text: Any) -> float:
        return float(len(_encode_utf8(str(text))))

    def write_utf8(buf: Any, text: Any, offset: Any, length: Any) -> float:
        view = realm.buffer_view(buf)
        off = int(offset)
        max_len = min(int(length), len(view) - off)
        if max_len <= 0:
            return 0.0
        raw = _encode_utf8(str(text))
        if len(raw) <= max_len:
            n = len(raw)
            view[off : off + n] = raw
            return float(n)
        cut = max_len
        while cut > 0 and (raw[cut] & 0xC0) == 0x80:
            cut -= 1
        view[off : off + cut] = raw[:cut]
        return float(cut)

    def write_utf16le(buf: Any, text: Any, offset: Any, length: Any) -> float:
        view = realm.buffer_view(buf)
        off = int(offset)
        max_len = min(int(length), len(view) - off) & ~1
        if max_len <= 0:
            return 0.0
        raw = str(text).encode("utf-16-le", "surrogatepass")[:max_len]
        n = len(raw) - (len(raw) & 1)
        view[off : off + n] = raw[:n]
        return float(n)

    def fill(buf: Any, pattern_buf: Any, start: Any, end: Any) -> None:
        view = realm.buffer_view(buf)
        s = int(start)
        e = int(end)
        n = e - s
        if n <= 0:
            return
        pat = bytes(realm.buffer_view(pattern_buf))
        if not pat:
            view[s:e] = b"\x00" * n
            return
        if len(pat) == 1:
            view[s:e] = pat * n
            return
        reps, rem = divmod(n, len(pat))
        view[s:e] = pat * reps + pat[:rem]

    def compare(
        a: Any, a_start: Any, a_end: Any, b: Any, b_start: Any, b_end: Any
    ) -> float:
        va = bytes(realm.buffer_view(a)[int(a_start) : int(a_end)])
        vb = bytes(realm.buffer_view(b)[int(b_start) : int(b_end)])
        if va < vb:
            return -1.0
        if va > vb:
            return 1.0
        return 0.0

    def index_of(hay: Any, needle: Any, offset: Any, is_last: Any, step: Any) -> float:
        h = bytes(realm.buffer_view(hay))
        n = bytes(realm.buffer_view(needle))
        off = int(offset)
        step_i = int(step)
        if not n:
            clamped = max(0, min(off, len(h)))
            if step_i == 2:
                clamped &= ~1
            return float(clamped)
        if not is_last:
            pos = max(0, off)
            while True:
                idx = h.find(n, pos)
                if idx == -1 or step_i == 1 or (idx & 1) == 0:
                    return float(idx)
                pos = idx + 1
        end = min(len(h), off + len(n))
        if end < len(n):
            return -1.0
        while True:
            idx = h.rfind(n, 0, end)
            if idx == -1 or step_i == 1 or (idx & 1) == 0:
                return float(idx)
            end = idx + len(n) - 1

    def swap(buf: Any, size: Any) -> None:
        view = realm.buffer_view(buf)
        ba = bytearray(view)
        sz = int(size)
        if sz == 2:
            ba[0::2], ba[1::2] = ba[1::2], ba[0::2]
        elif sz == 4:
            ba[0::4], ba[1::4], ba[2::4], ba[3::4] = (
                ba[3::4],
                ba[2::4],
                ba[1::4],
                ba[0::4],
            )
        elif sz == 8:
            for i in range(4):
                ba[i::8], ba[7 - i :: 8] = ba[7 - i :: 8], ba[i::8]
        view[:] = ba

    def is_utf8(buf: Any) -> bool:
        try:
            bytes(realm.buffer_view(buf)).decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False

    def is_ascii(buf: Any) -> bool:
        return bytes(realm.buffer_view(buf)).isascii()

    binding.set("encode", realm.host_function(encode, "encode", 2))
    binding.set("decode", realm.host_function(decode, "decode", 4))
    binding.set(
        "byteLengthUtf8", realm.host_function(byte_length_utf8, "byteLengthUtf8", 1)
    )
    binding.set("writeUtf8", realm.host_function(write_utf8, "writeUtf8", 4))
    binding.set("writeUtf16le", realm.host_function(write_utf16le, "writeUtf16le", 4))
    binding.set("fill", realm.host_function(fill, "fill", 4))
    binding.set("compare", realm.host_function(compare, "compare", 6))
    binding.set("indexOf", realm.host_function(index_of, "indexOf", 5))
    binding.set("swap", realm.host_function(swap, "swap", 2))
    binding.set("isUtf8", realm.host_function(is_utf8, "isUtf8", 1))
    binding.set("isAscii", realm.host_function(is_ascii, "isAscii", 1))
    return binding
