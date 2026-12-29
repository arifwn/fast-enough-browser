"""``internalBinding('zlib')``: the byte work of ``node:zlib`` with the standard
library's ``zlib`` (and ``compression.zstd`` where Python has it).

One *codec* is one Node stream's state. ``step`` takes new input, gives at
most about ``limit`` bytes of output and says whether there is more, so that
a small input that inflates to a huge one is never inflated at once. Jobs on
worker threads run the same ``step`` and never touch the realm. Names,
argument checks and the errors' classes are ``lib/zlib.js``'s.

Compressors write raw deflate and add the zlib or gzip wrapper here, so that
``params()`` can start a new compressor in the middle of a stream.
"""

from __future__ import annotations

import struct
import threading
import weakref
import zlib
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

from .fs import _threadpool_size, _WorkerPool

try:
    from compression import zstd
except ImportError:  # before 3.14, or built without it
    zstd = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

DEFLATE, INFLATE, GZIP, GUNZIP, DEFLATERAW, INFLATERAW, UNZIP = range(1, 8)
ZSTD_COMPRESS, ZSTD_DECOMPRESS = 10, 11

#: The flags of a step: there is more output to fetch; the compressed stream
#: has ended, so there will be no more output at all.
MORE, END = 1, 2

#: The compressed bytes given to the decompressor at once. What it does not
#: use is offered again, so a bigger slice costs more copying.
_SLICE = 32 * 1024

_ERRNO = {
    "Z_NEED_DICT": 2,
    "Z_STREAM_ERROR": -2,
    "Z_DATA_ERROR": -3,
    "Z_MEM_ERROR": -4,
    "Z_BUF_ERROR": -5,
}
_CODE_OF = {number: code for code, number in _ERRNO.items()}

_ZSTD_ERRORS = (
    ("Unknown frame descriptor", "ZSTD_error_prefix_unknown", 10),
    ("checksum", "ZSTD_error_checksum_wrong", 22),
    ("corrupt", "ZSTD_error_corruption_detected", 20),
    ("Corrupt", "ZSTD_error_corruption_detected", 20),
    ("too much memory", "ZSTD_error_frameParameter_windowTooLarge", 16),
    ("Dictionary mismatch", "ZSTD_error_dictionary_wrong", 32),
)


class CodecError(Exception):
    def __init__(self, code: str, message: str, errno: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.errno = errno


def _zlib_error(error: zlib.error) -> CodecError:
    text = str(error)
    number, _, rest = text.removeprefix("Error ").partition(" while ")
    try:
        errno = int(number)
    except ValueError:
        return CodecError("Z_DATA_ERROR", text, -3)
    detail = rest.partition(": ")[2]
    if errno == 2:
        return CodecError("Z_NEED_DICT", "Missing dictionary", 2)
    if rest.startswith("setting zdict"):
        return CodecError("Z_NEED_DICT", "Bad dictionary", 2)
    return CodecError(_CODE_OF.get(errno, "Z_DATA_ERROR"), detail or text, errno)


def _zstd_error(error: Exception) -> CodecError:
    text = str(error).rpartition(": ")[2]
    for needle, code, errno in _ZSTD_ERRORS:
        if needle in text:
            return CodecError(code, text, errno)
    return CodecError("ZSTD_error_GENERIC", text, 1)


def _truncated() -> CodecError:
    return CodecError("Z_BUF_ERROR", "unexpected end of file", -5)


def _junk() -> CodecError:
    return CodecError(
        "ERR_TRAILING_JUNK_AFTER_STREAM_END",
        "Trailing junk found after the end of the compressed stream",
    )


class Codec:
    """The base of every codec: ``step`` under a lock, since ``reset`` can come
    from the loop thread while a worker runs.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.restart()

    def restart(self) -> None:
        raise NotImplementedError

    def reset(self) -> None:
        with self.lock:
            self.restart()

    def step(
        self, data: bytes, flush: int, limit: int, final: bool
    ) -> tuple[bytes, int, int]:
        """``(output, input consumed, flags)``."""
        raise NotImplementedError

    def run(self, data: bytes, flush: int, maximum: int) -> tuple[bytes, int]:
        """All the output of ``data`` as the end of the input, never more than
        ``maximum`` bytes.
        """
        parts: list[bytes] = []
        size = consumed = 0
        with self.lock:
            while True:
                limit = min(maximum - size + 1, 1 << 20)
                out, used, flags = self.step(data, flush, limit, True)
                data = b""
                consumed += used
                size += len(out)
                if size > maximum:
                    raise CodecError(
                        "ERR_BUFFER_TOO_LARGE",
                        f"Cannot create a Buffer larger than {maximum} bytes",
                    )
                parts.append(out)
                if not flags & MORE:
                    return b"".join(parts), consumed


class Deflater(Codec):
    def __init__(
        self,
        mode: int,
        window_bits: int,
        level: int,
        mem_level: int,
        strategy: int,
        dictionary: bytes | None,
    ) -> None:
        self.mode = mode
        # Raw deflate has no window of 256 bytes; neither has zlib's wrapper.
        self.window_bits = max(window_bits, 9)
        self.level = level
        self.mem_level = mem_level
        self.strategy = strategy
        self.dictionary = None if mode == GZIP else dictionary
        super().__init__()

    def restart(self) -> None:
        self.compressor = self._compressor(self.dictionary)
        self.started = self.finished = False
        self.check = 1 if self.mode == DEFLATE else 0
        self.size = 0

    def _compressor(self, dictionary: bytes | None) -> Any:
        arguments = (
            self.level,
            zlib.DEFLATED,
            -self.window_bits,
            self.mem_level,
            self.strategy,
        )
        if dictionary:
            return zlib.compressobj(*arguments, dictionary)
        return zlib.compressobj(*arguments)

    def set_params(self, level: int, strategy: int) -> None:
        """Start a new compressor. The caller has flushed, so the stream is at
        a byte boundary and what comes next refers to nothing before it.
        """
        with self.lock:
            self.level, self.strategy = level, strategy
            if not self.finished:
                self.compressor = self._compressor(
                    None if self.started else self.dictionary
                )

    def _header(self) -> bytes:
        level = 6 if self.level == -1 else self.level
        fast = self.strategy >= zlib.Z_HUFFMAN_ONLY or level < 2
        if self.mode == GZIP:
            extra = 2 if level == 9 else 4 if fast else 0
            return b"\x1f\x8b\x08\x00\x00\x00\x00\x00" + bytes((extra, 3))
        if self.mode == DEFLATERAW:
            return b""
        method = 8 | (self.window_bits - 8) << 4
        flags = (0 if fast else 1 if level < 6 else 2 if level == 6 else 3) << 6
        if self.dictionary:
            flags |= 0x20
        flags += 31 - (method << 8 | flags) % 31
        header = bytes((method, flags))
        if self.dictionary:
            header += struct.pack(">I", zlib.adler32(self.dictionary))
        return header

    def step(
        self, data: bytes, flush: int, limit: int, final: bool
    ) -> tuple[bytes, int, int]:
        if self.finished:
            return b"", 0, END
        parts = []
        if not self.started:
            self.started = True
            parts.append(self._header())
        if data:
            parts.append(self.compressor.compress(data))
            if self.mode == GZIP:
                self.check = zlib.crc32(data, self.check)
                self.size += len(data)
            elif self.mode == DEFLATE:
                self.check = zlib.adler32(data, self.check)
        if flush != zlib.Z_NO_FLUSH:
            parts.append(self.compressor.flush(flush))
        flags = 0
        if flush == zlib.Z_FINISH:
            self.finished = True
            flags = END
            if self.mode == GZIP:
                parts.append(struct.pack("<II", self.check, self.size & 0xFFFFFFFF))
            elif self.mode == DEFLATE:
                parts.append(struct.pack(">I", self.check))
        return b"".join(parts), len(data), flags


class _Decompressing(Codec):
    """What the inflaters share: the input not used yet, and what may follow
    the end of a compressed stream.
    """

    def __init__(self, reject_junk: bool) -> None:
        self.reject_junk = reject_junk
        super().__init__()

    def restart(self) -> None:
        self.input = b""
        self.position = 0
        self.finished = False
        self.between = False
        self.failure: CodecError | None = None
        self.new_stream()

    def new_stream(self) -> None:
        raise NotImplementedError

    def next_member(self) -> bool:
        """Whether the bytes at ``position`` start another member."""
        raise NotImplementedError

    def decompress(self, limit: int) -> tuple[bytes, int, bool]:
        """``(output, input consumed, stream ended)`` from ``position``."""
        raise NotImplementedError

    def complete(self) -> bool:
        """Whether nothing is missing at the end of the input."""
        return self.finished or self.between

    def step(
        self, data: bytes, flush: int, limit: int, final: bool
    ) -> tuple[bytes, int, int]:
        if self.failure is not None:
            raise self.failure
        if data:
            rest = self.input[self.position :]
            self.input = rest + data if rest else data
            self.position = 0
        parts: list[bytes] = []
        size = consumed = 0
        try:
            while size < limit:
                left = len(self.input) - self.position
                if (self.finished or self.between) and left and self.reject_junk:
                    raise _junk()
                if self.finished:
                    self.input, self.position = b"", 0
                    break
                if self.between:
                    if not left:
                        break
                    if not self.next_member():
                        self.finished = True
                        continue
                    self.between = False
                    self.new_stream()
                out, used, ended = self.decompress(limit - size)
                consumed += used
                size += len(out)
                parts.append(out)
                if ended:
                    self.end_of_stream()
                elif not out and not used:
                    break
        except CodecError as error:
            self.failure = error
            if not size:
                raise
            return b"".join(parts), consumed, MORE
        # With rejectGarbageAfterEnd the output only ends with the input, since
        # what still comes may be an error.
        flags = END if self.finished and not self.reject_junk else 0
        if size >= limit:
            flags |= MORE
        elif final and self.wants_end(flush) and not self.complete():
            raise _truncated()
        return b"".join(parts), consumed, flags

    def end_of_stream(self) -> None:
        raise NotImplementedError

    def wants_end(self, flush: int) -> bool:
        """Whether input that stops short is an error under this flush."""
        return flush == zlib.Z_FINISH


class Inflater(_Decompressing):
    def __init__(
        self,
        mode: int,
        window_bits: int,
        dictionary: bytes | None,
        reject_junk: bool,
    ) -> None:
        self.mode = mode
        self.window_bits = window_bits
        self.dictionary = None if mode == GUNZIP else dictionary
        super().__init__(reject_junk)

    def new_stream(self) -> None:
        bits = self.window_bits
        if self.mode == INFLATERAW:
            bits = -bits
        elif self.mode == GUNZIP:
            bits += 16
        elif self.mode == UNZIP:
            bits += 32
        self.head = b""
        if self.dictionary:
            self.decompressor = zlib.decompressobj(bits, self.dictionary)
        else:
            self.decompressor = zlib.decompressobj(bits)

    def next_member(self) -> bool:
        # As Node: a zero byte ends the gzip members, anything else must be one.
        return self.input[self.position] != 0

    def decompress(self, limit: int) -> tuple[bytes, int, bool]:
        piece = self.input[self.position : self.position + _SLICE]
        if len(self.head) < 2:
            self.head += piece[: 2 - len(self.head)]
        state = self.decompressor
        try:
            out = state.decompress(piece, limit)
        except zlib.error as error:
            raise _zlib_error(error) from None
        left = state.unused_data if state.eof else state.unconsumed_tail
        used = len(piece) - len(left)
        self.position += used
        return out, used, state.eof

    def end_of_stream(self) -> None:
        if self.mode == GUNZIP or (self.mode == UNZIP and self.head == b"\x1f\x8b"):
            self.between = True
        else:
            self.finished = True


class ZstdDeflater(Codec):
    def __init__(self, options: dict[int, int], dictionary: bytes | None) -> None:
        self.options = options
        self.dictionary = dictionary
        super().__init__()

    def restart(self) -> None:
        self.compressor = zstd.ZstdCompressor(
            options=self.options, zstd_dict=_zstd_dict(self.dictionary)
        )
        self.finished = False

    def step(
        self, data: bytes, flush: int, limit: int, final: bool
    ) -> tuple[bytes, int, int]:
        if self.finished:
            return b"", 0, END
        try:
            out = self.compressor.compress(data, flush)
        except zstd.ZstdError as error:
            raise _zstd_error(error) from None
        self.finished = flush == zstd.ZstdCompressor.FLUSH_FRAME
        return out, len(data), END if self.finished else 0


class ZstdInflater(_Decompressing):
    def __init__(self, dictionary: bytes | None, reject_junk: bool) -> None:
        self.dictionary = dictionary
        super().__init__(reject_junk)

    def new_stream(self) -> None:
        self.decompressor = zstd.ZstdDecompressor(zstd_dict=_zstd_dict(self.dictionary))

    def next_member(self) -> bool:
        return self.input[self.position] == 0x28

    def decompress(self, limit: int) -> tuple[bytes, int, bool]:
        state = self.decompressor
        piece = b""
        if state.needs_input:
            piece = self.input[self.position : self.position + _SLICE]
        try:
            out = state.decompress(piece, limit)
        except zstd.ZstdError as error:
            raise _zstd_error(error) from None
        used = len(piece)
        self.position += used
        if state.eof:
            back = len(state.unused_data)
            self.position -= back
            used -= back
        return out, used, state.eof

    def end_of_stream(self) -> None:
        self.between = True

    def wants_end(self, flush: int) -> bool:
        return flush == zstd.ZstdCompressor.FLUSH_FRAME


def _zstd_dict(content: bytes | None) -> Any:
    if not content or len(content) < 8:
        return None
    raw = not content.startswith(b"\x37\xa4\x30\xec")
    return zstd.ZstdDict(content, is_raw=raw)


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    loop = runtime.loop
    binding: Any = realm.evaluate_script("({})")
    make_handle = realm.evaluate_script(
        "(step, stepAsync, run, runAsync, reset, params, close) =>"
        " ({ step, stepAsync, run, runAsync, reset, params, close })"
    )
    make_result = realm.evaluate_script(
        "(data, consumed, flags, errno, code, message) =>"
        " ({ data, consumed, flags, errno, code, message })"
    )
    pool: _WorkerPool | None = None

    def bytes_of(value: Any) -> bytes:
        if value is None or value is js.Undefined or value is js.Null:
            return b""
        try:
            return bytes(realm.buffer_view(value))
        except TypeError:  # detached: no bytes
            return b""

    def result(value: tuple[bytes, int, int] | CodecError) -> Any:
        if isinstance(value, CodecError):
            arguments = (js.Null, 0.0, 0.0, value.errno, value.code, value.message)
        else:
            data, consumed, flags = value
            buffer = realm.create_array_buffer(data) if data else js.Null
            arguments = (buffer, float(consumed), float(flags), 0.0, "", "")
        return realm.call(make_result, None, *arguments)

    def attempt(work: Any) -> Any:
        try:
            return work()
        except CodecError as error:
            return error
        except MemoryError:
            return CodecError("Z_MEM_ERROR", "not enough memory", -4)

    def submit(work: Any, callback: Any) -> None:
        nonlocal pool
        if pool is None:
            pool = _WorkerPool(_threadpool_size(runtime))
            weakref.finalize(runtime, pool.shutdown)

        def on_complete(value: Any, error: BaseException | None) -> None:
            if error is not None:
                value = CodecError("Z_STREAM_ERROR", str(error), -2)
            realm.call(callback, None, result(value))

        job = loop.start_job(on_complete)

        def task() -> None:
            try:
                value = attempt(work)
            except Exception as error:  # noqa: BLE001 - report it, do not hang
                job.complete(None, error)
                return
            job.complete(value, None)

        pool.submit(task)

    def handle(codec: Codec) -> Any:
        state: list[Codec | None] = [codec]

        def locked_step(data: bytes, flush: int, limit: int, final: bool) -> Any:
            found = state[0]
            if found is None:
                return b"", 0, 0
            with found.lock:
                out, consumed, flags = found.step(data, flush, limit, final)
            return out, consumed, flags

        def step(data: Any, flush: Any, limit: Any, final: Any) -> Any:
            arguments = (bytes_of(data), int(flush), int(limit), bool(final))
            return result(attempt(lambda: locked_step(*arguments)))

        def step_async(
            data: Any, flush: Any, limit: Any, final: Any, callback: Any
        ) -> None:
            arguments = (bytes_of(data), int(flush), int(limit), bool(final))
            submit(lambda: locked_step(*arguments), callback)

        def whole(data: bytes, flush: int, maximum: int) -> Any:
            found = state[0]
            assert found is not None
            out, consumed = found.run(data, flush, maximum)
            return out, consumed, END

        def run(data: Any, flush: Any, maximum: Any) -> Any:
            arguments = (bytes_of(data), int(flush), int(maximum))
            return result(attempt(lambda: whole(*arguments)))

        def run_async(data: Any, flush: Any, maximum: Any, callback: Any) -> None:
            arguments = (bytes_of(data), int(flush), int(maximum))
            submit(lambda: whole(*arguments), callback)

        def reset() -> None:
            if state[0] is not None:
                state[0].reset()

        def params(level: Any, strategy: Any) -> None:
            found = state[0]
            if isinstance(found, Deflater):
                found.set_params(int(level), int(strategy))

        def close() -> None:
            state[0] = None

        return realm.call(
            make_handle,
            None,
            realm.host_function(step, "step", 4),
            realm.host_function(step_async, "stepAsync", 5),
            realm.host_function(run, "run", 3),
            realm.host_function(run_async, "runAsync", 4),
            realm.host_function(reset, "reset", 0),
            realm.host_function(params, "params", 2),
            realm.host_function(close, "close", 0),
        )

    def make(codec: Any) -> Any:
        try:
            return handle(codec())
        except (ValueError, zlib.error):
            raise js.Error("Initialization failed") from None

    def deflater(
        mode: Any,
        window_bits: Any,
        level: Any,
        mem_level: Any,
        strategy: Any,
        dictionary: Any,
    ) -> Any:
        words = bytes_of(dictionary)
        return make(
            lambda: Deflater(
                int(mode),
                int(window_bits),
                int(level),
                int(mem_level),
                int(strategy),
                words or None,
            )
        )

    def inflater(mode: Any, window_bits: Any, dictionary: Any, reject: Any) -> Any:
        words = bytes_of(dictionary)
        return make(
            lambda: Inflater(int(mode), int(window_bits), words or None, bool(reject))
        )

    def zstd_compressor(keys: Any, values: Any, dictionary: Any) -> Any:
        """``keys`` and ``values`` are the parameters as two typed arrays."""
        options: dict[int, int] = {}
        for key, value in zip(
            realm.buffer_view(keys).cast("i"),
            realm.buffer_view(values).cast("i"),
            strict=True,
        ):
            try:
                parameter = zstd.CompressionParameter(key)
            except ValueError:
                return float(key)
            low, high = parameter.bounds()
            if parameter == zstd.CompressionParameter.compression_level:
                value = min(max(value, low), high)
            options[parameter] = value
        words = bytes_of(dictionary)
        return make(lambda: ZstdDeflater(options, words or None))

    def zstd_decompressor(dictionary: Any, reject: Any) -> Any:
        words = bytes_of(dictionary)
        return make(lambda: ZstdInflater(words or None, bool(reject)))

    def crc32(data: Any, value: Any) -> float:
        if isinstance(data, str):
            data = data.encode("utf-16-le", "surrogatepass")
            data = data.decode("utf-16-le", "replace").encode()
        else:
            data = bytes_of(data)
        return float(zlib.crc32(data, int(value)))

    binding.set("hasZstd", zstd is not None)
    for name, fn, length in (
        ("deflater", deflater, 6),
        ("inflater", inflater, 4),
        ("zstdCompressor", zstd_compressor, 3),
        ("zstdDecompressor", zstd_decompressor, 2),
        ("crc32", crc32, 2),
    ):
        binding.set(name, realm.host_function(fn, name, length))
    return binding
