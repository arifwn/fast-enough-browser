// Shared symbols and stream predicates (`internal/streams/utils`).
'use strict';

const { Error, Object, Symbol } = globalThis;
const { defineProperty: ObjectDefineProperty } = Object;
const SymbolIterator = Symbol.iterator;
const SymbolAsyncIterator = Symbol.asyncIterator;
const SymbolFor = Symbol.for;

class AbortError extends Error {
  constructor(message = 'The operation was aborted', options = undefined) {
    super(message, options);
    ObjectDefineProperty(this, 'code', {
      value: 'ABORT_ERR',
      enumerable: true,
      writable: true,
      configurable: true,
    });
    ObjectDefineProperty(this, 'name', {
      value: 'AbortError',
      enumerable: true,
      writable: true,
      configurable: true,
    });
  }
}

const kIsDestroyed = SymbolFor('nodejs.stream.destroyed');
const kIsErrored = SymbolFor('nodejs.stream.errored');
const kIsReadable = SymbolFor('nodejs.stream.readable');
const kIsWritable = SymbolFor('nodejs.stream.writable');
const kIsDisturbed = SymbolFor('nodejs.stream.disturbed');
const kIsClosedPromise = Symbol('kIsClosedPromise');
const kOnConstructed = Symbol('kOnConstructed');
const kOnDestroy = Symbol('kOnDestroy');

function nop() {}

function isReadableNodeStream(obj, strict = false) {
  return Boolean(
    obj &&
    typeof obj.pipe === 'function' &&
    typeof obj.on === 'function' &&
    (!strict ||
      (typeof obj.pause === 'function' && typeof obj.resume === 'function')) &&
    (!obj._writableState || obj._readableState?.readable !== false) &&
    (!obj._writableState || obj._readableState)
  );
}

function isWritableNodeStream(obj) {
  return Boolean(
    obj &&
    typeof obj.write === 'function' &&
    typeof obj.on === 'function' &&
    (!obj._readableState || obj._writableState?.writable !== false)
  );
}

function isDuplexNodeStream(obj) {
  return Boolean(
    obj &&
    typeof obj.pipe === 'function' &&
    obj._readableState &&
    typeof obj.pause === 'function' &&
    typeof obj.resume === 'function' &&
    typeof obj.write === 'function' &&
    typeof obj.on === 'function'
  );
}

function isNodeStream(obj) {
  return Boolean(
    obj &&
    (obj._readableState ||
      obj._writableState ||
      (typeof obj.write === 'function' && typeof obj.on === 'function') ||
      (typeof obj.pipe === 'function' && typeof obj.on === 'function'))
  );
}

function isReadableStream(obj) {
  return Boolean(
    obj &&
    !isNodeStream(obj) &&
    typeof obj.pipeThrough === 'function' &&
    typeof obj.getReader === 'function' &&
    typeof obj.cancel === 'function'
  );
}

function isWritableStream(obj) {
  return Boolean(
    obj &&
    !isNodeStream(obj) &&
    typeof obj.getWriter === 'function' &&
    typeof obj.abort === 'function' &&
    typeof obj.close === 'function'
  );
}

function isTransformStream(obj) {
  return Boolean(
    obj &&
    !isNodeStream(obj) &&
    typeof obj.readable === 'object' &&
    typeof obj.writable === 'object'
  );
}

function isWebStream(obj) {
  return isReadableStream(obj) || isWritableStream(obj) || isTransformStream(obj);
}

function isIterable(obj, isAsync) {
  if (obj == null) return false;
  if (isAsync === true) return typeof obj[SymbolAsyncIterator] === 'function';
  if (isAsync === false) return typeof obj[SymbolIterator] === 'function';
  return (
    typeof obj[SymbolAsyncIterator] === 'function' ||
    typeof obj[SymbolIterator] === 'function'
  );
}

function isDestroyed(stream) {
  if (!isNodeStream(stream)) return null;
  const wState = stream._writableState;
  const rState = stream._readableState;
  const state = wState || rState;
  return Boolean(stream.destroyed || stream[kIsDestroyed] || state?.destroyed);
}

function isWritableEnded(stream) {
  if (!isWritableNodeStream(stream)) return null;
  if (stream.writableEnded === true) return true;
  const wState = stream._writableState;
  if (wState?.errored) return false;
  if (typeof wState?.ended !== 'boolean') return null;
  return wState.ended;
}

function isWritableFinished(stream, strict) {
  if (!isWritableNodeStream(stream)) return null;
  if (stream.writableFinished === true) return true;
  const wState = stream._writableState;
  if (wState?.errored) return false;
  if (typeof wState?.finished !== 'boolean') return null;
  return Boolean(
    wState.finished || (strict === false && wState.ended === true && wState.length === 0)
  );
}

function isReadableEnded(stream) {
  if (!isReadableNodeStream(stream)) return null;
  if (stream.readableEnded === true) return true;
  const rState = stream._readableState;
  if (!rState || rState.errored) return false;
  if (typeof rState.ended !== 'boolean') return null;
  return rState.ended;
}

function isReadableFinished(stream, strict) {
  if (!isReadableNodeStream(stream)) return null;
  const rState = stream._readableState;
  if (rState?.errored) return false;
  if (typeof rState?.endEmitted !== 'boolean') return null;
  return Boolean(
    rState.endEmitted ||
    (strict === false && rState.ended === true && rState.length === 0)
  );
}

function isReadable(stream) {
  if (stream && stream[kIsReadable] != null) return stream[kIsReadable];
  if (typeof stream?.readable !== 'boolean') return null;
  if (isDestroyed(stream)) return false;
  return (
    isReadableNodeStream(stream) &&
    stream.readable &&
    !isReadableFinished(stream)
  );
}

function isWritable(stream) {
  if (stream && stream[kIsWritable] != null) return stream[kIsWritable];
  if (typeof stream?.writable !== 'boolean') return null;
  if (isDestroyed(stream)) return false;
  return (
    isWritableNodeStream(stream) &&
    stream.writable &&
    !isWritableEnded(stream)
  );
}

function isFinished(stream, opts) {
  if (!isNodeStream(stream)) return null;

  const wState = stream._writableState;
  const rState = stream._readableState;
  const state = wState || rState;

  if (!wState && !rState) {
    return isClosed(stream);
  }

  let writable = opts?.writable ?? Boolean(wState);
  let readable = opts?.readable ?? Boolean(rState);

  if (writable && !isWritableNodeStream(stream)) writable = false;
  if (readable && !isReadableNodeStream(stream)) readable = false;

  const errored = isErrored(stream);
  if (errored) return true;

  if (writable && !isWritableFinished(stream, false)) return false;
  if (readable && !isReadableFinished(stream, false)) return false;

  if (state.closed) return true;
  return false;
}

function isWritableErrored(stream) {
  if (!isNodeStream(stream)) return null;
  if (stream.writableErrored) return stream.writableErrored;
  return stream._writableState?.errored ?? null;
}

function isReadableErrored(stream) {
  if (!isNodeStream(stream)) return null;
  if (stream.readableErrored) return stream.readableErrored;
  return stream._readableState?.errored ?? null;
}

function isClosed(stream) {
  if (!isNodeStream(stream)) return null;
  if (typeof stream.closed === 'boolean') return stream.closed;
  const wState = stream._writableState;
  const rState = stream._readableState;
  if (typeof wState?.closed === 'boolean' || typeof rState?.closed === 'boolean') {
    return Boolean(wState?.closed || rState?.closed);
  }
  return null;
}

function willEmitClose(stream) {
  if (!isNodeStream(stream)) return null;
  const wState = stream._writableState;
  const rState = stream._readableState;
  const state = wState || rState;
  if (!state) return false;
  return state.emitClose;
}

function isErrored(stream) {
  if (!stream) return false;
  if (stream[kIsErrored] != null) return Boolean(stream[kIsErrored]);
  if (stream._readableState || stream._writableState) {
    return Boolean(
      stream._readableState?.errorEmitted ||
      stream._writableState?.errorEmitted
    );
  }
  return Boolean(stream.errored);
}

function isDisturbed(stream) {
  return Boolean(
    stream &&
    (stream[kIsDisturbed] ||
      stream.readableDidRead ||
      stream.readableAborted)
  );
}

module.exports = {
  AbortError,
  kIsClosedPromise,
  kIsDestroyed,
  kIsDisturbed,
  kIsErrored,
  kIsReadable,
  kIsWritable,
  kOnConstructed,
  kOnDestroy,
  nop,
  isReadableNodeStream,
  isWritableNodeStream,
  isDuplexNodeStream,
  isNodeStream,
  isReadableStream,
  isWritableStream,
  isTransformStream,
  isWebStream,
  isIterable,
  isDestroyed,
  isWritableEnded,
  isWritableFinished,
  isReadableEnded,
  isReadableFinished,
  isReadable,
  isWritable,
  isFinished,
  isWritableErrored,
  isReadableErrored,
  isClosed,
  willEmitClose,
  isErrored,
  isDisturbed,
};
