// Node's finished() / end-of-stream (`internal/streams/end_of_stream`).
'use strict';

const { codes } = require('internal/errors');
const { nextTick } = require('process');
const {
  AbortError,
  isClosed,
  isNodeStream,
  isReadableEnded,
  isReadableErrored,
  isReadableFinished,
  isReadableNodeStream,
  isWritableEnded,
  isWritableErrored,
  isWritableFinished,
  isWritableNodeStream,
  nop,
  willEmitClose,
} = require('internal/streams/utils');

const { Symbol } = globalThis;

function validateAbortSignal(signal, name) {
  if (signal === undefined) return;
  const AbortSig = globalThis.AbortSignal;
  if (typeof AbortSig === 'function') {
    if (!(signal instanceof AbortSig)) {
      throw new codes.ERR_INVALID_ARG_TYPE(name, 'AbortSignal', signal);
    }
  } else if (
    signal === null ||
    typeof signal !== 'object' ||
    typeof signal.aborted !== 'boolean' ||
    typeof signal.addEventListener !== 'function'
  ) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'AbortSignal', signal);
  }
}

function isRequest(stream) {
  return stream.setHeader && typeof stream.abort === 'function';
}

function eos(stream, options, callback) {
  if (arguments.length === 2) {
    callback = options;
    options = {};
  } else if (options == null) {
    options = {};
  } else if (typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
  }

  if (typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }

  if (!isNodeStream(stream)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'stream',
      ['ReadableStream', 'WritableStream', 'Stream'],
      stream
    );
  }

  validateAbortSignal(options.signal, 'options.signal');

  let called = false;
  const ondone = (...args) => {
    if (called) return;
    called = true;
    cleanup();
    callback(...args);
  };

  const wState = stream._writableState;
  const rState = stream._readableState;

  let readable = options.readable || (options.readable !== false && Boolean(rState));
  let writable = options.writable || (options.writable !== false && Boolean(wState));

  if (!rState && !wState) {
    readable = options.readable ?? isReadableNodeStream(stream);
    writable = options.writable ?? isWritableNodeStream(stream);
  }

  let readableFinished = readable ? Boolean(isReadableFinished(stream, false)) : true;
  let writableFinished = writable ? Boolean(isWritableFinished(stream, false)) : true;

  const errored = isWritableErrored(stream) || isReadableErrored(stream);
  if (errored) {
    if (options.error !== false) {
      nextTick(ondone, errored);
      return nop;
    }
  }

  const closed = isClosed(stream);
  if (closed) {
    if ((readable && !readableFinished) || (writable && !writableFinished)) {
      nextTick(ondone, new codes.ERR_STREAM_PREMATURE_CLOSE());
    } else {
      nextTick(ondone);
    }
    return nop;
  }

  const waitForClose = willEmitClose(stream);
  if (!waitForClose && readableFinished && writableFinished) {
    nextTick(ondone);
    return nop;
  }

  if (options.signal?.aborted) {
    nextTick(ondone, new AbortError(undefined, { cause: options.signal.reason }));
    return nop;
  }

  const onfinish = () => {
    writableFinished = true;
    if (stream.destroyed) return;
    if (!waitForClose && readableFinished) {
      ondone();
    }
  };

  const onend = () => {
    readableFinished = true;
    if (stream.destroyed) return;
    if (!waitForClose && writableFinished) {
      ondone();
    }
  };

  const onerror = (err) => {
    ondone(err);
  };

  const onclose = () => {
    const rErr = isReadableErrored(stream);
    const wErr = isWritableErrored(stream);
    const err = rErr || wErr;
    if (err) {
      ondone(err);
      return;
    }
    if (readable && !(readableFinished || isReadableEnded(stream))) {
      ondone(new codes.ERR_STREAM_PREMATURE_CLOSE());
      return;
    }
    if (writable && !(writableFinished || isWritableEnded(stream))) {
      ondone(new codes.ERR_STREAM_PREMATURE_CLOSE());
      return;
    }
    ondone();
  };

  const onlegacyfinish = () => {
    if (!stream.writableFinished) {
      writableFinished = true;
    }
  };

  const onrequest = () => {
    stream.req.on('finish', onfinish);
  };

  let onabort;
  if (options.signal) {
    onabort = () => {
      ondone(new AbortError(undefined, { cause: options.signal.reason }));
    };
    options.signal.addEventListener('abort', onabort, { once: true });
  }

  if (isRequest(stream)) {
    stream.on('complete', onfinish);
    stream.on('abort', onclose);
    if (stream.req) onrequest();
    else stream.on('request', onrequest);
  } else {
    if (writable && !wState) {
      stream.on('end', onlegacyfinish);
      stream.on('close', onlegacyfinish);
    }
    if (writable) stream.on('finish', onfinish);
    if (readable) stream.on('end', onend);
  }

  if (options.error !== false) {
    stream.on('error', onerror);
  }
  stream.on('close', onclose);

  function cleanup() {
    stream.removeListener('complete', onfinish);
    stream.removeListener('abort', onclose);
    stream.removeListener('request', onrequest);
    if (stream.req) stream.req.removeListener('finish', onfinish);
    stream.removeListener('end', onlegacyfinish);
    stream.removeListener('close', onlegacyfinish);
    stream.removeListener('finish', onfinish);
    stream.removeListener('end', onend);
    stream.removeListener('error', onerror);
    stream.removeListener('close', onclose);
    if (options.signal && onabort) {
      options.signal.removeEventListener('abort', onabort);
    }
  }

  return cleanup;
}

module.exports = eos;
