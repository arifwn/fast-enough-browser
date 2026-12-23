"""The parser of a document, over input that comes all at once or in chunks.

:class:`Parser` joins the tokenizer and the tree builder. :func:`parse` and
:func:`parse_bytes` are the one-chunk cases. See ADR 0033.
"""

from __future__ import annotations

from collections.abc import Callable

from fastenough.utils.encoding import (
    bom_sniff,
    decode_with_bom,
    get_encoding,
    incremental_decoder,
)
from fastenough.utils.progress import ProgressEvent, _reporter

from ..errors import InvalidStateError
from ..nodes import Document
from .encoding import PRESCAN_LIMIT, sniff_encoding
from .tokenizer import Tokenizer
from .treebuilder import _ChangeEncoding, _TreeBuilder

_BOM_LENGTHS = {"UTF-8": 3, "UTF-16BE": 2, "UTF-16LE": 2}


class Parser:
    """An HTML parser that is given its input in chunks.

    ``feed`` takes text and ``feed_bytes`` takes bytes, whose encoding is found
    as for :func:`parse_bytes` (with ``transport_encoding`` and
    ``default_encoding``); one parser takes one of the two. ``close`` says the
    input has ended. ``document`` is the tree so far. Every chunk may end
    anywhere, inside a tag or a character reference too, and the result does not
    depend on where.

    ``progress`` is told how far the parsing is, as ``parse-document`` work
    counted in characters (:mod:`fastenough.utils.progress`). A callback that
    raises stops the parser for good.
    """

    def __init__(
        self,
        *,
        transport_encoding: str | None = None,
        default_encoding: str = "windows-1252",
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> None:
        if get_encoding(default_encoding) is None:
            raise ValueError(f"unknown default encoding: {default_encoding!r}")
        self._transport_encoding = transport_encoding
        self._default_encoding = default_encoding
        self._reporter = _reporter(progress)
        self._work = None
        self._builder = _TreeBuilder()
        self._tokenizer = Tokenizer._open()
        self._kind: str | None = None
        self._decoder = None
        self._encoding = ""
        # The bytes so far, while the encoding may still change.
        self._bytes = bytearray()
        self._closed = False
        self._finished = False
        self._aborted = False
        self._running = False

    @property
    def document(self) -> Document:
        """The document as far as it has been parsed.

        A ``<meta>`` that changes the encoding of bytes starts again, in this
        same object.
        """
        return self._builder.document

    def feed(self, text: str) -> None:
        """Parse ``text``, the next chunk of the input."""
        if not isinstance(text, str):
            raise TypeError(f"expected str, not {type(text).__name__}")
        self._check_open("feed")
        self._set_kind("text")
        self._start_work()
        self._tokenizer._append(text)
        self._pump()

    def feed_bytes(self, data: bytes | bytearray | memoryview) -> None:
        """Parse ``data``, the next chunk of the input as bytes."""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError(
                f"expected bytes, bytearray, or memoryview, not {type(data).__name__}"
            )
        self._check_open("feed_bytes")
        self._set_kind("bytes")
        self._start_work()
        if self._decoder is None or self._builder._tentative_encoding is not None:
            self._bytes += data
        if self._decoder is None:
            self._start_decoding(final=False)
        else:
            self._tokenizer._append(self._decoder.decode(bytes(data)))
        self._pump()

    def close(self) -> None:
        """End the input. Closing again does nothing."""
        self._check_usable()
        if self._closed:
            return
        self._start_work()
        self._closed = True
        if self._kind == "bytes":
            if self._decoder is None:
                self._start_decoding(final=True)
            else:
                self._tokenizer._append(self._decoder.decode(b"", True))
        self._pump()

    # Input

    def _check_usable(self) -> None:
        if self._aborted:
            raise InvalidStateError("the parser was stopped")

    def _check_open(self, name: str) -> None:
        self._check_usable()
        if self._closed:
            raise InvalidStateError(f"{name}() after close()")

    def _set_kind(self, kind: str) -> None:
        if self._kind is None:
            self._kind = kind
        elif self._kind != kind:
            raise TypeError("a parser takes text or bytes, not both")

    def _start_decoding(self, *, final: bool) -> None:
        """Choose the encoding, once there are enough bytes, and decode them."""
        data = self._bytes
        # A certain encoding needs only the bytes of a BOM.
        certain = len(data) >= 3 and (
            bom_sniff(data) is not None
            or get_encoding(self._transport_encoding or "") is not None
        )
        if not (final or certain or len(data) >= PRESCAN_LIMIT):
            return
        encoding, confidence = sniff_encoding(
            data,
            transport_encoding=self._transport_encoding,
            default_encoding=self._default_encoding,
        )
        start = _BOM_LENGTHS[encoding] if bom_sniff(data) is not None else 0
        tentative = encoding if confidence == "tentative" else None
        self._builder._tentative_encoding = tentative
        self._decode_from(encoding, bytes(data[start:]), final)
        if tentative is None:
            self._bytes = bytearray()

    def _decode_from(self, encoding: str, data: bytes, final: bool) -> None:
        self._encoding = encoding
        self._builder.document.character_set = encoding
        self._decoder = incremental_decoder(encoding)
        self._tokenizer._append(self._decoder.decode(data, final))

    def _restart(self, encoding: str) -> None:
        """Parse the bytes so far again, in ``encoding``, into the same document."""
        document = self._builder.document
        for child in document.child_nodes:
            child.parent = None
        document.child_nodes.clear()
        document.mode = "no-quirks"
        builder = _TreeBuilder()
        builder.document = document
        self._builder = builder
        self._tokenizer = Tokenizer._open()
        data = bytes(self._bytes)
        self._bytes = bytearray()
        if bom_sniff(data) is not None:
            data = data[_BOM_LENGTHS[bom_sniff(data)] :]
        self._end_work()
        self._start_work()
        self._decode_from(encoding, data, self._closed)

    # Parsing

    def _pump(self) -> None:
        """Parse what there is."""
        if self._running:
            return
        self._running = True
        try:
            while not self._finished:
                tokenizer = self._tokenizer
                builder = self._builder
                if self._closed:
                    tokenizer._finish()
                try:
                    builder.run_available(tokenizer, self._work)
                except _ChangeEncoding as change:
                    self._restart(change.encoding)
                    continue
                builder._commit_text()
                if self._decoder is not None and builder._tentative_encoding is None:
                    self._bytes = bytearray()
                if not self._closed:
                    break
                builder.finish()
                self._end_work()
                self._finished = True
        except BaseException as error:
            self._abort(error)
            raise
        finally:
            self._running = False

    def _abort(self, error: BaseException) -> None:
        self._aborted = True
        self._builder._commit_text()
        work, self._work = self._work, None
        if work is not None:
            if isinstance(error, Exception):
                work.end(error)
            else:
                self._reporter._abort(error)

    def _start_work(self) -> None:
        if self._reporter is not None and self._work is None and not self._finished:
            try:
                self._work = self._reporter.start("parse-document")
            except BaseException as error:
                self._abort(error)
                raise

    def _end_work(self) -> None:
        work, self._work = self._work, None
        if work is not None:
            work.end()

    # Whole input, for parse() and parse_bytes()

    def _parse_whole(self, html: str) -> None:
        tokenizer = Tokenizer(html)
        builder = self._builder
        if self._reporter is None:
            builder.run(tokenizer)
        else:
            with self._reporter.start("parse-document", total=len(html)) as work:
                builder.run(tokenizer, work)
        self._closed = self._finished = True

    def _parse_whole_bytes(self, data) -> None:
        reporter = self._reporter
        change = None
        with _work_of(reporter) as work:
            encoding, confidence = sniff_encoding(
                data,
                transport_encoding=self._transport_encoding,
                default_encoding=self._default_encoding,
            )
            text = decode_with_bom(data, encoding)
            if work is not None:
                work.step(0, len(text))
            builder = self._builder
            if confidence == "tentative":
                builder._tentative_encoding = encoding
            try:
                builder.run(Tokenizer(text), work)
            except _ChangeEncoding as error:
                # Not a failure: this piece of work ends here.
                change = error
        if change is not None:
            encoding = change.encoding
            with _work_of(reporter) as work:
                text = decode_with_bom(data, encoding)
                if work is not None:
                    work.step(0, len(text))
                self._builder = builder = _TreeBuilder()
                builder.run(Tokenizer(text), work)
        builder.document.character_set = encoding
        self._closed = self._finished = True


class _NoWork:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return None


def _work_of(reporter):
    """The ``parse-document`` work of ``reporter``, or nothing without one."""
    return _NoWork() if reporter is None else reporter.start("parse-document")


def parse(
    html: str, *, progress: Callable[[ProgressEvent], object] | None = None
) -> Document:
    """Parse an HTML string into a ``Document``.

    Every call uses a new parser, so this is safe to call from several threads.

    ``progress`` is told how far it is (:mod:`fastenough.utils.progress`), as
    ``parse-document`` work counted in characters. The parser does not know the
    URL of the page, so the events have no ``resource``.
    """
    parser = Parser(progress=progress)
    parser._parse_whole(html)
    return parser.document


def parse_bytes(
    data: bytes | bytearray | memoryview,
    *,
    transport_encoding: str | None = None,
    default_encoding: str = "windows-1252",
    progress: Callable[[ProgressEvent], object] | None = None,
) -> Document:
    """Sniff the encoding of ``data`` and parse it into a ``Document``.

    Follows HTML Standard §13.2.3: BOM sniffing (certain),
    ``transport_encoding`` (certain), prescan of the first 1024 bytes
    (tentative), and ``default_encoding`` (tentative). If a ``<meta>``
    declaration encountered while confidence is tentative declares a
    different encoding, the input is decoded and parsed once more with that
    encoding as certain. Optional frameset-parent and autodetection steps
    are not implemented.

    ``progress`` is as for :func:`parse`, and the decoding of the bytes belongs
    to the work. A second parse for another encoding is a second piece of work.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"expected bytes, bytearray, or memoryview, not {type(data).__name__}"
        )
    parser = Parser(
        transport_encoding=transport_encoding,
        default_encoding=default_encoding,
        progress=progress,
    )
    parser._parse_whole_bytes(data)
    return parser.document
