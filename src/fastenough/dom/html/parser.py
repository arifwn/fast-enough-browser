"""The parser of a document, over input that comes all at once or in chunks.

:class:`Parser` joins the tokenizer and the tree builder. :func:`parse` and
:func:`parse_bytes` are the one-chunk cases. See ADR 0033.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable

from fastenough.utils.encoding import (
    bom_sniff,
    decode_with_bom,
    get_encoding,
    incremental_decoder,
)
from fastenough.utils.progress import ProgressEvent, _reporter
from fastenough.utils.url import document_base_url

from .._agent import report_exception
from ..errors import InvalidStateError, NotSupportedError
from ..events import fire_event
from ..mutation import run_checkpoint
from ..nodes import _NO_DOCUMENT_OPEN, Document
from .encoding import PRESCAN_LIMIT, sniff_encoding
from .scripting import Script, ScriptHost, prepare
from .tokenizer import Tokenizer
from .treebuilder import _ChangeEncoding, _TreeBuilder

_BOM_LENGTHS = {"UTF-8": 3, "UTF-16BE": 2, "UTF-16LE": 2}

# How deep calls of document.write may nest before they are ignored, as in
# Chrome: a script that writes a script that writes, and so on, stops here.
_MAX_WRITE_DEPTH = 21


class Parser:
    """An HTML parser that is given its input in chunks.

    ``feed`` takes text and ``feed_bytes`` takes bytes, whose encoding is found
    as for :func:`parse_bytes` (with ``transport_encoding`` and
    ``default_encoding``); one parser takes one of the two. ``close`` says the
    input has ended. ``document`` is the tree so far. Every chunk may end
    anywhere, inside a tag or a character reference too, and the result does not
    depend on where.

    ``host`` runs the scripts (see :class:`ScriptHost`) and turns scripting on;
    without one, no script runs. ``scripting`` sets the scripting flag by
    itself, which only changes how ``<noscript>`` parses; it cannot be off
    with a host. ``url`` is the document's URL, against which script ``src``
    values are resolved.

    A script writes into the input with ``document.write``. When the input has
    been parsed, the document becomes ``interactive`` (``readystatechange``),
    the ``defer`` scripts run and ``DOMContentLoaded`` is fired. Without a
    host it is then ``complete``; with one, the host calls
    :meth:`finish_loading` once everything has loaded, and fires ``load``.

    ``progress`` is told how far the parsing is, as ``parse-document`` work
    counted in characters (:mod:`fastenough.utils.progress`). A callback that
    raises stops the parser for good.
    """

    def __init__(
        self,
        *,
        host: ScriptHost | None = None,
        url: str | None = None,
        scripting: bool | None = None,
        transport_encoding: str | None = None,
        default_encoding: str = "windows-1252",
        progress: Callable[[ProgressEvent], object] | None = None,
    ) -> None:
        if get_encoding(default_encoding) is None:
            raise ValueError(f"unknown default encoding: {default_encoding!r}")
        if scripting is None:
            scripting = host is not None
        elif host is not None and not scripting:
            raise ValueError("a script host needs scripting to be enabled")
        self._host = host
        self._url = url
        self._scripting = scripting
        self._transport_encoding = transport_encoding
        self._default_encoding = default_encoding
        self._reporter = _reporter(progress)
        self._work = None
        self._builder = self._new_builder()
        self._tokenizer = Tokenizer._open()
        # Input that has arrived but is not yet in the tokenizer: it may not
        # go there while a script has an insertion point in the middle.
        self._incoming: deque[str] = deque()
        self._kind: str | None = None
        self._decoder = None
        self._encoding = ""
        # The bytes so far, while the encoding may still change.
        self._bytes = bytearray()
        self._closed = False
        # The end of the file has been processed, and DOMContentLoaded fired.
        self._eof = False
        self._parsed = False
        self._aborted = False
        self._running = False
        # The scripts waiting: the pending parsing-blocking script, those that
        # run when the document has been parsed, the async ones not ready yet
        # and those ready to run. ``_tasks`` holds queued events.
        self._pending: Script | None = None
        self._deferred: deque[Script] = deque()
        self._async: dict[Script, None] = {}
        self._async_ready: deque[Script] = deque()
        self._tasks: deque[Callable[[], object]] = deque()
        # How many scripts are being run, which gives an insertion point, and
        # the "script nesting level".
        self._insertion = 0
        self._nesting = 0
        self._executing = 0
        self._ignore_destructive = 0
        self._write_depth = 0
        self._too_deep = False

    @property
    def document(self) -> Document:
        """The document as far as it has been parsed.

        A ``<meta>`` that changes the encoding of bytes starts again, in this
        same object.
        """
        return self._builder.document

    @property
    def blocking_script(self) -> Script | None:
        """The script the parser is waiting for, if it has stopped for one."""
        return self._pending

    def feed(self, text: str) -> None:
        """Parse ``text``, the next chunk of the input."""
        if not isinstance(text, str):
            raise TypeError(f"expected str, not {type(text).__name__}")
        self._check_open("feed")
        self._set_kind("text")
        self._start_work()
        self._incoming.append(text)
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
            self._incoming.append(self._decoder.decode(bytes(data)))
        self._pump()

    def close(self) -> None:
        """End the input. Closing again does nothing.

        With a script waiting, the parsing goes on when it is ready.
        """
        self._check_usable()
        if self._closed:
            return
        self._start_work()
        self._closed = True
        if self._kind == "bytes":
            if self._decoder is None:
                self._start_decoding(final=True)
            else:
                self._incoming.append(self._decoder.decode(b"", True))
        self._pump()

    def finish_loading(self) -> None:
        """Make the document ``complete``, firing ``readystatechange``.

        A host calls this once all that delays the ``load`` event has loaded,
        and then fires ``load`` itself. It raises ``InvalidStateError`` before
        ``DOMContentLoaded`` and while an async script has not run. Without a
        host the parser does it itself. Calling it again does nothing.
        """
        self._check_usable()
        document = self._builder.document
        if document.ready_state == "complete":
            return
        if not self._parsed or self._async or self._async_ready or self._running:
            raise InvalidStateError("the document is still loading")
        self._complete()

    def _complete(self) -> None:
        document = self._builder.document
        document._parser = None
        self._set_ready_state("complete")

    def _set_ready_state(self, state: str) -> None:
        document = self._builder.document
        document._ready_state = state
        fire_event(document, "readystatechange")

    # document.write

    def _write(self, text: str) -> None:
        """The document write steps."""
        if self._aborted:
            return
        if not self._insertion:
            if self._ignore_destructive:
                return
            raise NotSupportedError(_NO_DOCUMENT_OPEN)
        self._write_depth += 1
        try:
            # Once too deep, every write is ignored until the outermost ends.
            self._too_deep = self._write_depth > _MAX_WRITE_DEPTH or (
                self._write_depth > 1 and self._too_deep
            )
            if self._too_deep:
                return
            self._tokenizer._append(text)
            # A script that has to wait holds the rest back.
            if self._pending is None:
                self._builder.run_available(self._tokenizer, self._work)
                self._builder._commit_text()
        finally:
            self._write_depth -= 1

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
        self._incoming.append(self._decoder.decode(data, final))

    def _restart(self, encoding: str) -> None:
        """Parse the bytes so far again, in ``encoding``, into the same document."""
        document = self._builder.document
        for child in document.child_nodes:
            child.parent = None
        document.child_nodes.clear()
        document.mode = "no-quirks"
        builder = self._new_builder(document)
        self._builder = builder
        self._tokenizer = Tokenizer._open()
        self._incoming.clear()
        data = bytes(self._bytes)
        self._bytes = bytearray()
        if bom_sniff(data) is not None:
            data = data[_BOM_LENGTHS[bom_sniff(data)] :]
        self._end_work()
        self._start_work()
        self._decode_from(encoding, data, self._closed)

    # Parsing

    def _new_builder(self, document: Document | None = None) -> _TreeBuilder:
        builder = _TreeBuilder(
            scripting=self._scripting,
            script_hook=None if self._host is None else self._script_end,
        )
        if document is not None:
            builder.document = document
        builder.document._scripting = self._scripting
        builder.document._ready_state = "loading"
        builder.document._parser = self
        return builder

    def _pump(self) -> None:
        """Do all that can be done now."""
        if self._running:
            return
        self._running = True
        try:
            while not self._aborted and self._step():
                pass
        except BaseException as error:
            self._abort(error)
            raise
        finally:
            self._running = False

    def _step(self) -> bool:
        """Do one thing; False if there is nothing left to do for now."""
        if self._tasks:
            self._tasks.popleft()()
        elif self._async_ready:
            self._execute(self._async_ready.popleft())
        elif self._pending is not None:
            script = self._pending
            if not script.is_ready:
                return False
            self._pending = None
            self._builder.paused = False
            self._with_insertion_point(self._execute, script)
        elif not self._eof:
            return self._parse_more()
        elif self._deferred:
            if not self._deferred[0].is_ready:
                return False
            self._execute(self._deferred.popleft())
        elif not self._parsed:
            self._parsed = True
            fire_event(self._builder.document, "DOMContentLoaded", bubbles=True)
            if self._host is None:
                self._complete()
        else:
            return False
        return True

    def _parse_more(self) -> bool:
        """Tokenize the input there is, up to a script that has to wait."""
        tokenizer = self._tokenizer
        builder = self._builder
        while self._incoming:
            tokenizer._append(self._incoming.popleft())
        if self._closed:
            tokenizer._finish()
        try:
            builder.run_available(tokenizer, self._work)
        except _ChangeEncoding as change:
            self._restart(change.encoding)
            return True
        builder._commit_text()
        if self._decoder is not None and builder._tentative_encoding is None:
            self._bytes = bytearray()
        if self._pending is not None or self._incoming:
            return True
        if not self._closed:
            return bool(self._tasks or self._async_ready)
        builder.finish()
        self._end_work()
        self._eof = True
        self._set_ready_state("interactive")
        return True

    # Scripts

    def _script_end(self, element) -> None:
        """The parser's steps at the end tag of a script."""
        self._builder._commit_text()
        if not self._executing:
            run_checkpoint()
        self._with_insertion_point(self._prepare, element)
        if self._pending is not None:
            self._builder.paused = True

    def _with_insertion_point(self, function, argument) -> None:
        """Call ``function(argument)`` with the insertion point defined."""
        tokenizer = self._tokenizer
        saved = tokenizer._push_insertion_point()
        self._insertion += 1
        self._nesting += 1
        try:
            function(argument)
        finally:
            self._nesting -= 1
            self._insertion -= 1
            tokenizer._pop_insertion_point(saved)

    def _prepare(self, element) -> None:
        builder = self._builder
        script = prepare(
            element,
            document_base_url(self._url, builder.base_href),
            builder.document.character_set,
        )
        if script is None:
            return
        if script == "error":
            self._tasks.append(lambda: fire_event(element, "error"))
            return
        # The host has seen the document: it cannot be parsed again.
        builder._tentative_encoding = None
        self._bytes = bytearray()
        if script.mode == "immediate":
            self._execute(script)
            return
        if script.mode == "blocking":
            self._pending = script
        elif script.mode == "defer":
            self._deferred.append(script)
        else:
            self._async[script] = None
        script._parser = self
        try:
            self._host.fetch(script)
        except Exception as error:  # noqa: BLE001 - a script error
            report_exception(error, script)
            if not script.is_ready:
                script.fail()

    def _script_ready(self, script: Script) -> None:
        if self._aborted:
            return
        if script in self._async:
            del self._async[script]
            self._async_ready.append(script)
        self._pump()

    def _execute(self, script: Script) -> None:
        """ "Execute the script element"."""
        element = script.element
        if script.failed:
            fire_event(element, "error")
            return
        # "Ignore-destructive-writes": such a script may not wipe the document.
        counted = script.external or script.type == "module"
        if counted:
            self._ignore_destructive += 1
        self._executing += 1
        try:
            self._host.execute(script)
        except Exception as error:  # noqa: BLE001 - a script error
            report_exception(error, script)
        finally:
            self._executing -= 1
            if counted:
                self._ignore_destructive -= 1
        reporter = self._reporter
        if reporter is not None and reporter.failure is not None:
            # The host swallowed a cancellation from a progress callback.
            raise reporter.failure
        if not self._executing:
            run_checkpoint()
        if script.external:
            fire_event(element, "load")

    def _abort(self, error: BaseException) -> None:
        self._aborted = True
        self._builder.document._parser = None
        self._builder._commit_text()
        work, self._work = self._work, None
        if work is not None:
            if isinstance(error, Exception):
                work.end(error)
            else:
                self._reporter._abort(error)

    def _start_work(self) -> None:
        if self._reporter is not None and self._work is None and not self._eof:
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
        self._closed = self._eof = self._parsed = True
        builder.document._ready_state = "complete"
        builder.document._parser = None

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
        self._closed = self._eof = self._parsed = True
        builder.document._ready_state = "complete"
        builder.document._parser = None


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
