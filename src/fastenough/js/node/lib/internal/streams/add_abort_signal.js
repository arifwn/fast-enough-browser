// Node's addAbortSignal (`internal/streams/add_abort_signal`).
'use strict';

const { codes } = require('internal/errors');
const eos = require('internal/streams/end_of_stream');
const { AbortError, isNodeStream } = require('internal/streams/utils');

function validateAbortSignal(signal, name) {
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

function addAbortSignalNoValidate(signal, stream) {
  if (typeof signal !== 'object' || !('aborted' in signal)) {
    return stream;
  }

  function onAbort() {
    stream.destroy(new AbortError(undefined, { cause: signal.reason }));
  }

  if (signal.aborted) {
    onAbort();
  } else {
    signal.addEventListener('abort', onAbort, { once: true });
    eos(stream, () => {
      if (typeof signal.removeEventListener === 'function') {
        signal.removeEventListener('abort', onAbort);
      }
    });
  }

  return stream;
}

function addAbortSignal(signal, stream) {
  validateAbortSignal(signal, 'signal');
  if (!isNodeStream(stream)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'stream',
      ['ReadableStream', 'WritableStream', 'Stream'],
      stream
    );
  }
  return addAbortSignalNoValidate(signal, stream);
}

module.exports = {
  addAbortSignal,
  addAbortSignalNoValidate,
  validateAbortSignal,
};
