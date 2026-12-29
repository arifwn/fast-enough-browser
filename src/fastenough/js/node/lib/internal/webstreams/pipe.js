// ReadableStream.prototype.pipeTo and pipeThrough (`internal/webstreams/
// pipe`), written from the Streams Standard's ReadableStreamPipeTo.
//
// The loop is one promise reaction per chunk, and each write starts in a
// microtask of its own, so that a chunk does not run down a chain of pipes
// on the stack.
'use strict';

const { validateAbortSignal } = require('internal/validators');
const readable = require('internal/webstreams/readablestream');
const writable = require('internal/webstreams/writablestream');
const {
  codes,
  invalidState,
  markHandled,
  noop,
  promiseReject,
  promiseThen,
  resolvedWith,
  toDictionary,
  upon,
  withResolvers,
} = require('internal/webstreams/util');

const {
  defaultReaderRead,
  isReadableStream,
  isReadableStreamLocked,
  readableStreamCancel,
  releaseReader,
  ReadableStreamDefaultReader,
} = readable;
const {
  closeQueuedOrInFlight,
  isWritableStream,
  isWritableStreamLocked,
  writableStreamAbort,
  writerCloseWithErrorPropagation,
  writerRelease,
  writerWrite,
  WritableStreamDefaultWriter,
} = writable;
const kReadable = readable.kStream;
const kReader = readable.kReader;
const kWritable = writable.kStream;
const kWriter = writable.kWriter;
const PromiseAll = Promise.all.bind(Promise);
const PromiseCtor = Promise;

// PipeOptions, in the order WebIDL reads a dictionary.
function pipeOptions(options) {
  const dictionary = toDictionary(options, 'options');
  const preventAbort = !!dictionary.preventAbort;
  const preventCancel = !!dictionary.preventCancel;
  const preventClose = !!dictionary.preventClose;
  const signal = dictionary.signal;
  try {
    validateAbortSignal(signal, 'options.signal');
  } catch {
    // The same error, with the constructor these files' errors have.
    throw new codes.ERR_INVALID_ARG_TYPE('options.signal', 'AbortSignal', signal);
  }
  return { preventAbort, preventCancel, preventClose, signal };
}

// Call with a stream that is a ReadableStream; throws are the caller's to
// turn into a rejection.
function pipeTo(source, destination, options) {
  if (!isWritableStream(destination)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'transform.writable', 'WritableStream', destination);
  }
  const checked = pipeOptions(options);
  if (isReadableStreamLocked(source)) {
    throw invalidState('The ReadableStream is locked');
  }
  if (isWritableStreamLocked(destination)) {
    throw invalidState('The WritableStream is locked');
  }
  return pipe(source, destination, checked);
}

function pipeThrough(source, transform, options) {
  const output = transform?.readable;
  if (!isReadableStream(output)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'transform.readable', 'ReadableStream', output);
  }
  const input = transform.writable;
  if (!isWritableStream(input)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'transform.writable', 'WritableStream', input);
  }
  const checked = pipeOptions(options);
  if (isReadableStreamLocked(source)) {
    throw invalidState('The ReadableStream is locked');
  }
  if (isWritableStreamLocked(input)) {
    throw invalidState('The WritableStream is locked');
  }
  markHandled(pipe(source, input, checked));
  return output;
}

function pipe(source, destination, options) {
  const { preventAbort, preventCancel, preventClose, signal } = options;
  const reader = new ReadableStreamDefaultReader(source);
  const writer = new WritableStreamDefaultWriter(destination);
  source[kReadable].disturbed = true;
  const done = withResolvers();
  const sourceState = source[kReadable];
  const destinationState = destination[kWritable];
  let shuttingDown = false;
  // The write of the last chunk read; a shutdown waits for it.
  let currentWrite = resolvedWith(undefined);
  let onAbort;

  const finalize = (failed, error) => {
    writerRelease(writer);
    releaseReader(reader);
    if (onAbort !== undefined) signal.removeEventListener('abort', onAbort);
    if (failed) done.reject(error);
    else done.resolve(undefined);
  };

  const waitForWrites = () => {
    const last = currentWrite;
    return promiseThen(last, () => (
      last === currentWrite ? undefined : waitForWrites()));
  };

  const shutdown = (action, failed, error) => {
    if (shuttingDown) return;
    shuttingDown = true;
    const act = () => {
      if (action === undefined) {
        finalize(failed, error);
        return;
      }
      upon(action(), () => finalize(failed, error),
           (actionError) => finalize(true, actionError));
    };
    if (destinationState.state === 'writable' &&
        !closeQueuedOrInFlight(destination)) {
      upon(waitForWrites(), act);
    } else {
      act();
    }
  };

  const sourceErrored = () => {
    const error = sourceState.storedError;
    shutdown(preventAbort
      ? undefined : () => writableStreamAbort(destination, error), true, error);
  };
  const destinationErrored = () => {
    const error = destinationState.storedError;
    shutdown(preventCancel
      ? undefined : () => readableStreamCancel(source, error), true, error);
  };
  const sourceClosed = () => {
    shutdown(preventClose
      ? undefined : () => writerCloseWithErrorPropagation(writer), false);
  };

  if (signal !== undefined) {
    const abort = () => {
      const error = signal.reason;
      shutdown(() => {
        const actions = [];
        if (!preventAbort) {
          actions.push(destinationState.state === 'writable'
            ? writableStreamAbort(destination, error)
            : resolvedWith(undefined));
        }
        if (!preventCancel) {
          actions.push(sourceState.state === 'readable'
            ? readableStreamCancel(source, error)
            : resolvedWith(undefined));
        }
        return PromiseAll(actions);
      }, true, error);
    };
    if (signal.aborted) {
      abort();
      return done.promise;
    }
    onAbort = abort;
    signal.addEventListener('abort', onAbort, { once: true });
  }

  // One step: wait for room, read a chunk, start its write. True when the
  // source has no more.
  const step = () => {
    if (shuttingDown) return resolvedWith(true);
    return promiseThen(writer[kWriter].ready.promise, () => {
      if (shuttingDown) return true;
      return new PromiseCtor((resolve, reject) => {
        defaultReaderRead(reader, {
          chunkSteps: (chunk) => {
            currentWrite = promiseThen(
              promiseThen(resolvedWith(undefined),
                          () => writerWrite(writer, chunk)),
              undefined, noop);
            resolve(false);
          },
          closeSteps: () => resolve(true),
          errorSteps: reject,
        });
      });
    });
  };
  const loop = () => {
    upon(step(), (finished) => {
      if (!finished) loop();
    }, noop);
  };

  // Errors and closing both ways, in the order the standard checks them,
  // for what has happened already and for what happens later.
  const { closed: sourceDone } = reader[kReader];
  const { closed: destinationDone } = writer[kWriter];
  if (sourceState.state === 'errored') sourceErrored();
  else upon(sourceDone.promise, undefined, sourceErrored);
  if (destinationState.state === 'errored') destinationErrored();
  else upon(destinationDone.promise, undefined, destinationErrored);
  if (sourceState.state === 'closed') sourceClosed();
  else upon(sourceDone.promise, sourceClosed, noop);
  if (closeQueuedOrInFlight(destination) || destinationState.state === 'closed') {
    const error = invalidState('Destination WritableStream is closed');
    shutdown(preventCancel
      ? undefined : () => readableStreamCancel(source, error), true, error);
  }

  loop();
  return done.promise;
}

module.exports = { pipeThrough, pipeTo };
