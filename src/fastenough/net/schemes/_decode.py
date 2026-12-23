"""``gzip`` and ``deflate`` content codings, decoded as the body arrives."""

from __future__ import annotations

import zlib
from collections.abc import Iterator

from ..context import FetchContext
from ..errors import DecodeError

__all__ = ["Decoder", "decoders_for"]

_PIECE = 1 << 16
_MAX_CODINGS = 5
# Each member costs a copy of what follows it, so a server sending millions of
# empty ones would keep the client busy.
_MAX_MEMBERS = 1000
# Codings a browser knows and this client does not.
_UNSUPPORTED = frozenset({"br", "compress", "x-compress", "zstd"})


class Decoder:
    """One coding. ``feed`` yields decoded pieces, bounded by the body limit."""

    def __init__(self, gzip: bool, context: FetchContext) -> None:
        self._gzip = gzip
        self._context = context
        self._inflate: zlib._Decompress | None = None
        self._head = b""
        self._members = 0
        self._size = 0
        self._done = False

    def _start(self, head: bytes) -> bool:
        if self._gzip:
            # What follows the last member and is not another is ignored.
            if self._members and head[:2] != b"\x1f\x8b":
                return False
            bits = 16 + zlib.MAX_WBITS
        else:
            # "deflate" is meant to be a zlib stream, but some send it bare.
            zlib_header = head[0] & 0x0F == 8 and (head[0] * 256 + head[1]) % 31 == 0
            bits = zlib.MAX_WBITS if zlib_header else -zlib.MAX_WBITS
        self._inflate = zlib.decompressobj(bits)
        return True

    def feed(self, data: bytes) -> Iterator[bytes]:
        while data and not self._done:
            if self._inflate is None:
                data = self._head + data
                if len(data) < 2:
                    self._head = data
                    return
                self._head = b""
                if not self._start(data):
                    self._done = True
                    return
            inflate = self._inflate
            assert inflate is not None
            while True:
                try:
                    piece = inflate.decompress(data, _PIECE)
                except zlib.error as error:
                    raise DecodeError(f"bad compressed body: {error}") from error
                self._size += len(piece)
                self._context.check_size(self._size)
                self._context.remaining()
                if piece:
                    yield piece
                data = inflate.unconsumed_tail
                if inflate.eof or (not data and len(piece) < _PIECE):
                    break
            if inflate.eof:
                data = inflate.unused_data
                self._inflate = None
                self._members += 1
                if self._members > _MAX_MEMBERS:
                    raise DecodeError(f"over {_MAX_MEMBERS} gzip members")
                self._done = not self._gzip

    def finish(self) -> None:
        """Raise if the stream stopped half way."""
        if self._inflate is not None or (self._head and not self._members):
            raise DecodeError("the compressed body is cut short")


def decoders_for(values: list[str], context: FetchContext) -> list[Decoder]:
    """The decoders for the ``Content-Encoding`` fields, in decoding order."""
    codings = [
        coding.strip(" \t").lower() for value in values for coding in value.split(",")
    ]
    decoders = []
    for coding in reversed(codings):
        if coding in _UNSUPPORTED:
            raise DecodeError(f"unsupported content coding {coding!r}")
        if coding in ("gzip", "x-gzip", "deflate"):
            decoders.append(Decoder(coding != "deflate", context))
        # Anything else ("identity", "none", a charset by mistake) is ignored.
    if len(decoders) > _MAX_CODINGS:
        raise DecodeError(f"over {_MAX_CODINGS} content codings")
    return decoders
