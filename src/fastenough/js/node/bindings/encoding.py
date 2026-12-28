"""``internalBinding('encoding')``: WHATWG ``TextEncoder`` and ``TextDecoder``
backed by :mod:`fastenough.utils.encoding`.
"""

from __future__ import annotations

import codecs
import re
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.utils.encoding import decode as whatwg_decode
from fastenough.utils.encoding import get_encoding, incremental_decoder

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_SURROGATE_RE = re.compile("[\ud800-\udfff]")


class _InvalidEncodedData(Exception):
    """Raised internally when ``fatal=True`` sees invalid bytes."""


def _well_formed(text: str) -> str:
    """Turn paired surrogates into astral characters and lone ones into U+FFFD."""
    if _SURROGATE_RE.search(text) is None:
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _encode_utf8(text: str) -> bytes:
    return _well_formed(text).encode("utf-8")


def _decode_utf16_unit(
    code_unit: int, state: list[Any], fatal: bool, out: list[str]
) -> None:
    lead = state[1]
    if lead is not None:
        state[1] = None
        if 0xDC00 <= code_unit <= 0xDFFF:
            out.append(chr(0x10000 + ((lead - 0xD800) << 10) + (code_unit - 0xDC00)))
            return
        if fatal:
            raise _InvalidEncodedData
        out.append("\ufffd")
    if 0xD800 <= code_unit <= 0xDBFF:
        state[1] = code_unit
    elif 0xDC00 <= code_unit <= 0xDFFF:
        if fatal:
            raise _InvalidEncodedData
        out.append("\ufffd")
    else:
        out.append(chr(code_unit))


class _Utf16Stream:
    """WHATWG Encoding Standard §14.1 UTF-16LE/BE incremental decoder."""

    def __init__(self, is_be: bool, fatal: bool) -> None:
        self._is_be = is_be
        self._fatal = fatal
        # [lead_byte, lead_surrogate]
        self._state: list[Any] = [None, None]

    def decode(self, data: bytes, final: bool = False) -> str:
        out: list[str] = []
        state = self._state
        is_be = self._is_be
        fatal = self._fatal
        for byte in data:
            lead_byte = state[0]
            if lead_byte is None:
                state[0] = byte
                continue
            state[0] = None
            unit = (lead_byte << 8) | byte if is_be else lead_byte | (byte << 8)
            _decode_utf16_unit(unit, state, fatal, out)
        if final and (state[0] is not None or state[1] is not None):
            state[0] = None
            state[1] = None
            if fatal:
                raise _InvalidEncodedData
            out.append("\ufffd")
        return "".join(out)


class _StrictUtf8Stream:
    """Strict UTF-8 incremental decoder raising :class:`_InvalidEncodedData`."""

    def __init__(self) -> None:
        self._dec = codecs.getincrementaldecoder("utf-8")("strict")

    def decode(self, data: bytes, final: bool = False) -> str:
        try:
            return self._dec.decode(data, final)
        except UnicodeDecodeError:
            raise _InvalidEncodedData from None


class _FatalWrapper:
    """Wraps a non-UTF-8/UTF-16 incremental decoder to reject replacement chars."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def decode(self, data: bytes, final: bool = False) -> str:
        text = self._inner.decode(data, final)
        if "\ufffd" in text:
            raise _InvalidEncodedData
        return text


def _make_raw_decoder(canonical: str, fatal: bool) -> Any:
    if canonical in ("UTF-16LE", "UTF-16BE"):
        return _Utf16Stream(canonical == "UTF-16BE", fatal)
    if canonical == "UTF-8":
        return _StrictUtf8Stream() if fatal else incremental_decoder("UTF-8")
    inner = incremental_decoder(canonical)
    return _FatalWrapper(inner) if fatal else inner


def _bom_bytes(canonical: str) -> bytes:
    if canonical == "UTF-8":
        return b"\xef\xbb\xbf"
    if canonical == "UTF-16LE":
        return b"\xff\xfe"
    if canonical == "UTF-16BE":
        return b"\xfe\xff"
    return b""


class _TextDecoderState:
    """Streaming decoder with WHATWG BOM stripping and error reset."""

    def __init__(self, canonical: str, fatal: bool, ignore_bom: bool) -> None:
        self.canonical = canonical
        self.fatal = fatal
        self.ignore_bom = ignore_bom
        self._bom = _bom_bytes(canonical)
        self.reset()

    def reset(self) -> None:
        self._bom_pending = bytearray()
        self._bom_done = self.ignore_bom or not self._bom
        self._decoder = _make_raw_decoder(self.canonical, self.fatal)

    def step(self, data: bytes, stream: bool) -> str | None:
        final = not stream
        try:
            payload = data
            if not self._bom_done:
                self._bom_pending += data
                pending = bytes(self._bom_pending)
                bom = self._bom
                if len(pending) >= len(bom):
                    self._bom_done = True
                    self._bom_pending.clear()
                    payload = pending.removeprefix(bom)
                elif final or not bom.startswith(pending):
                    self._bom_done = True
                    self._bom_pending.clear()
                    payload = pending
                else:
                    return ""
            text = self._decoder.decode(payload, final)
        except _InvalidEncodedData:
            self.reset()
            return None
        if final:
            self.reset()
        return text


def _one_shot_decode(
    canonical: str, data: bytes, fatal: bool, ignore_bom: bool
) -> str | None:
    bom = _bom_bytes(canonical)
    if not ignore_bom and bom and data.startswith(bom):
        data = data[len(bom) :]
    if canonical in ("UTF-16LE", "UTF-16BE"):
        try:
            return _Utf16Stream(canonical == "UTF-16BE", fatal).decode(data, True)
        except _InvalidEncodedData:
            return None
    if canonical == "UTF-8":
        if fatal:
            try:
                return data.decode("utf-8", "strict")
            except UnicodeDecodeError:
                return None
        return whatwg_decode(data, "UTF-8")
    text = whatwg_decode(data, canonical)
    if fatal and "\ufffd" in text:
        return None
    return text


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    make_result = realm.evaluate_script("(read, written) => ({ read, written })")

    def resolve_encoding(label: Any) -> Any:
        canonical = get_encoding(str(label))
        if canonical is None or canonical == "replacement":
            return js.Undefined
        return canonical.lower()

    def encode_utf8(text: Any) -> js.Object:
        return realm.create_array_buffer(_encode_utf8(str(text)))

    def encode_into(text: Any, dest: Any) -> js.Object:
        try:
            view = realm.buffer_view(dest)
        except TypeError:
            return realm.call(make_result, None, 0.0, 0.0)
        max_bytes = len(view)
        src = _well_formed(str(text))
        if max_bytes == 0 or not src:
            return realm.call(make_result, None, 0.0, 0.0)
        if src.isascii():
            count = min(len(src), max_bytes)
            view[:count] = src[:count].encode("ascii")
            return realm.call(make_result, None, float(count), float(count))
        read = 0
        written = 0
        for ch in src:
            raw = ch.encode("utf-8")
            need = len(raw)
            if written + need > max_bytes:
                break
            view[written : written + need] = raw
            written += need
            read += 2 if ord(ch) >= 0x10000 else 1
        return realm.call(make_result, None, float(read), float(written))

    def _raw_bytes(buf: Any) -> bytes:
        if buf is None or buf is js.Undefined:
            return b""
        try:
            return bytes(realm.buffer_view(buf))
        except TypeError:
            return b""

    def decode(encoding: Any, buf: Any, fatal: Any, ignore_bom: Any) -> Any:
        canonical = get_encoding(str(encoding))
        assert canonical is not None
        result = _one_shot_decode(
            canonical, _raw_bytes(buf), bool(fatal), bool(ignore_bom)
        )
        return js.Null if result is None else result

    def create_decoder(encoding: Any, fatal: Any, ignore_bom: Any) -> js.Object:
        canonical = get_encoding(str(encoding))
        assert canonical is not None
        state = _TextDecoderState(canonical, bool(fatal), bool(ignore_bom))

        def step(buf: Any, stream: Any) -> Any:
            result = state.step(_raw_bytes(buf), bool(stream))
            return js.Null if result is None else result

        return realm.host_function(step, "decodeChunk", 2)

    binding.set(
        "resolveEncoding", realm.host_function(resolve_encoding, "resolveEncoding", 1)
    )
    binding.set("encodeUtf8", realm.host_function(encode_utf8, "encodeUtf8", 1))
    binding.set("encodeInto", realm.host_function(encode_into, "encodeInto", 2))
    binding.set("decode", realm.host_function(decode, "decode", 4))
    binding.set(
        "createDecoder", realm.host_function(create_decoder, "createDecoder", 3)
    )
    return binding
