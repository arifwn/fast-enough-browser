// WritableStream, its writer and controller (`internal/webstreams/
// writablestream`), written from the Streams Standard. The function names
// follow its abstract operations.
'use strict';

const { inspect } = require('internal/util/inspect');
const {
  codes,
  Queue,
  customInspect,
  defineInterface,
  dequeueValue,
  enqueueValueWithSize,
  highWaterMarkOf,
  illegalConstructor,
  inspectAs,
  invalidState,
  invalidThis,
  kConstruct,
  markHandled,
  noop,
  optionalFunction,
  promiseCall,
  promiseReject,
  readStrategy,
  resetQueue,
  resolvedWith,
  sizeAlgorithmOf,
  sizeOne,
  toSource,
  upon,
  withResolvers,
} = require('internal/webstreams/util');

const { apply: ReflectApply } = Reflect;

const kStream = Symbol('kStream');
const kWriter = Symbol('kWriter');
const kController = Symbol('kController');
const kAbortSteps = Symbol('kAbortSteps');
const kErrorSteps = Symbol('kErrorSteps');
// The queue's mark for "close after what is before".
const kCloseSentinel = Symbol('kCloseSentinel');

// A promise with its resolvers that knows whether it is still pending.
function deferred() {
  const { promise, resolve, reject } = withResolvers();
  const result = {
    promise,
    pending: true,
    resolve(value) {
      result.pending = false;
      resolve(value);
    },
    reject(reason) {
      result.pending = false;
      reject(reason);
    },
  };
  return result;
}

function resolvedDeferred() {
  const result = deferred();
  result.resolve(undefined);
  return result;
}

function rejectedDeferred(reason) {
  const result = deferred();
  result.reject(reason);
  markHandled(result.promise);
  return result;
}

// ------------------------------------------------------------------------
// The stream

function initializeWritableStream(stream) {
  stream[kStream] = {
    state: 'writable',
    storedError: undefined,
    writer: undefined,
    controller: undefined,
    writeRequests: new Queue(),
    inFlightWriteRequest: undefined,
    closeRequest: undefined,
    inFlightCloseRequest: undefined,
    pendingAbortRequest: undefined,
    backpressure: false,
  };
}

function isWritableStream(value) {
  return value !== null && typeof value === 'object' && kStream in value;
}

function isWritableStreamLocked(stream) {
  return stream[kStream].writer !== undefined;
}

class WritableStream {
  constructor(sink = {}, strategy = {}) {
    if (sink === kConstruct) {
      initializeWritableStream(this);
      return;
    }
    const dictionary = toSource(sink, 'sink');
    const type = dictionary.type;
    const rawStrategy = readStrategy(strategy);
    if (type !== undefined) {
      throw new codes.ERR_INVALID_ARG_VALUE.RangeError('type', inspect(type));
    }
    initializeWritableStream(this);
    const size = sizeAlgorithmOf(rawStrategy);
    const highWaterMark = highWaterMarkOf(rawStrategy, 1);
    setUpControllerFromSink(this, dictionary, highWaterMark, size);
  }

  get locked() {
    if (!isWritableStream(this)) throw invalidThis('WritableStream');
    return isWritableStreamLocked(this);
  }

  abort(reason = undefined) {
    if (!isWritableStream(this)) {
      return promiseReject(invalidThis('WritableStream'));
    }
    if (isWritableStreamLocked(this)) {
      return promiseReject(invalidState('WritableStream is locked'));
    }
    return writableStreamAbort(this, reason);
  }

  close() {
    if (!isWritableStream(this)) {
      return promiseReject(invalidThis('WritableStream'));
    }
    if (isWritableStreamLocked(this)) {
      return promiseReject(invalidState('WritableStream is locked'));
    }
    if (closeQueuedOrInFlight(this)) {
      return promiseReject(invalidState('Failure closing WritableStream'));
    }
    return writableStreamClose(this);
  }

  getWriter() {
    if (!isWritableStream(this)) throw invalidThis('WritableStream');
    return new WritableStreamDefaultWriter(this);
  }

  [customInspect](depth, options) {
    if (!isWritableStream(this)) throw invalidThis('WritableStream');
    return inspectAs(this, {
      locked: isWritableStreamLocked(this),
      state: this[kStream].state,
    }, depth, options);
  }
}
defineInterface(WritableStream, 'WritableStream',
                ['locked', 'abort', 'close', 'getWriter']);

function createWritableStream(
  start, write, close, abort, highWaterMark = 1, size = sizeOne) {
  const stream = new WritableStream(kConstruct);
  const controller = new WritableStreamDefaultController(kConstruct);
  setUpController(
    stream, controller, start, write, close, abort, highWaterMark, size);
  return stream;
}

function writableStreamAbort(stream, reason) {
  const data = stream[kStream];
  if (data.state === 'closed' || data.state === 'errored') {
    return resolvedWith(undefined);
  }
  signalAbort(data.controller, reason);
  // The abort signal ran the program's listeners.
  if (data.state === 'closed' || data.state === 'errored') {
    return resolvedWith(undefined);
  }
  if (data.pendingAbortRequest !== undefined) {
    return data.pendingAbortRequest.promise;
  }
  let wasAlreadyErroring = false;
  if (data.state === 'erroring') {
    wasAlreadyErroring = true;
    reason = undefined;
  }
  const request = deferred();
  request.reason = reason;
  request.wasAlreadyErroring = wasAlreadyErroring;
  data.pendingAbortRequest = request;
  if (!wasAlreadyErroring) startErroring(stream, reason);
  return request.promise;
}

function writableStreamClose(stream) {
  const data = stream[kStream];
  if (data.state === 'closed' || data.state === 'errored') {
    return promiseReject(invalidState(
      data.state === 'closed' ? 'WritableStream is closed'
        : 'WritableStream is errored'));
  }
  const request = deferred();
  data.closeRequest = request;
  if (data.writer !== undefined && data.backpressure &&
      data.state === 'writable') {
    data.writer[kWriter].ready.resolve(undefined);
  }
  controllerClose(data.controller);
  return request.promise;
}

function addWriteRequest(stream) {
  const request = deferred();
  stream[kStream].writeRequests.push(request);
  return request.promise;
}

function closeQueuedOrInFlight(stream) {
  const data = stream[kStream];
  return data.closeRequest !== undefined ||
    data.inFlightCloseRequest !== undefined;
}

function dealWithRejection(stream, error) {
  if (stream[kStream].state === 'writable') startErroring(stream, error);
  else finishErroring(stream);
}

function startErroring(stream, reason) {
  const data = stream[kStream];
  data.state = 'erroring';
  data.storedError = reason;
  if (data.writer !== undefined) ensureReadyRejected(data.writer, reason);
  if (!hasOperationInFlight(stream) && data.controller[kController].started) {
    finishErroring(stream);
  }
}

function finishErroring(stream) {
  const data = stream[kStream];
  data.state = 'errored';
  data.controller[kErrorSteps]();
  const { storedError, writeRequests } = data;
  data.writeRequests = new Queue();
  while (writeRequests.length > 0) writeRequests.shift().reject(storedError);
  const abort = data.pendingAbortRequest;
  if (abort === undefined) {
    rejectCloseAndClosedIfNeeded(stream);
    return;
  }
  data.pendingAbortRequest = undefined;
  if (abort.wasAlreadyErroring) {
    abort.reject(storedError);
    rejectCloseAndClosedIfNeeded(stream);
    return;
  }
  const result = data.controller[kAbortSteps](abort.reason);
  upon(result, () => {
    abort.resolve(undefined);
    rejectCloseAndClosedIfNeeded(stream);
  }, (reason) => {
    abort.reject(reason);
    rejectCloseAndClosedIfNeeded(stream);
  });
}

function finishInFlightWrite(stream) {
  const data = stream[kStream];
  data.inFlightWriteRequest.resolve(undefined);
  data.inFlightWriteRequest = undefined;
}

function finishInFlightWriteWithError(stream, error) {
  const data = stream[kStream];
  data.inFlightWriteRequest.reject(error);
  data.inFlightWriteRequest = undefined;
  dealWithRejection(stream, error);
}

function finishInFlightClose(stream) {
  const data = stream[kStream];
  data.inFlightCloseRequest.resolve(undefined);
  data.inFlightCloseRequest = undefined;
  if (data.state === 'erroring') {
    // The abort came too late to stop the close.
    data.storedError = undefined;
    if (data.pendingAbortRequest !== undefined) {
      data.pendingAbortRequest.resolve(undefined);
      data.pendingAbortRequest = undefined;
    }
  }
  data.state = 'closed';
  if (data.writer !== undefined) data.writer[kWriter].closed.resolve(undefined);
}

function finishInFlightCloseWithError(stream, error) {
  const data = stream[kStream];
  data.inFlightCloseRequest.reject(error);
  data.inFlightCloseRequest = undefined;
  if (data.pendingAbortRequest !== undefined) {
    data.pendingAbortRequest.reject(error);
    data.pendingAbortRequest = undefined;
  }
  dealWithRejection(stream, error);
}

function hasOperationInFlight(stream) {
  const data = stream[kStream];
  return data.inFlightWriteRequest !== undefined ||
    data.inFlightCloseRequest !== undefined;
}

function rejectCloseAndClosedIfNeeded(stream) {
  const data = stream[kStream];
  if (data.closeRequest !== undefined) {
    data.closeRequest.reject(data.storedError);
    markHandled(data.closeRequest.promise);
    data.closeRequest = undefined;
  }
  if (data.writer !== undefined) {
    const { closed } = data.writer[kWriter];
    closed.reject(data.storedError);
    markHandled(closed.promise);
  }
}

function updateBackpressure(stream, backpressure) {
  const data = stream[kStream];
  if (data.writer !== undefined && backpressure !== data.backpressure) {
    const writer = data.writer[kWriter];
    if (backpressure) writer.ready = deferred();
    else writer.ready.resolve(undefined);
  }
  data.backpressure = backpressure;
}

// ------------------------------------------------------------------------
// The writer

function isWriter(value) {
  return value !== null && typeof value === 'object' && kWriter in value;
}

function ensureClosedRejected(writer, error) {
  const data = writer[kWriter];
  if (data.closed.pending) {
    data.closed.reject(error);
    markHandled(data.closed.promise);
  } else {
    data.closed = rejectedDeferred(error);
  }
}

function ensureReadyRejected(writer, error) {
  const data = writer[kWriter];
  if (data.ready.pending) {
    data.ready.reject(error);
    markHandled(data.ready.promise);
  } else {
    data.ready = rejectedDeferred(error);
  }
}

function writerDesiredSize(writer) {
  const { stream } = writer[kWriter];
  const { state, controller } = stream[kStream];
  if (state === 'errored' || state === 'erroring') return null;
  if (state === 'closed') return 0;
  return controllerDesiredSize(controller);
}

function notBound() {
  return invalidState('Writer is not bound to a WritableStream');
}

function writerClose(writer) {
  return writableStreamClose(writer[kWriter].stream);
}

function writerCloseWithErrorPropagation(writer) {
  const { stream } = writer[kWriter];
  const { state, storedError } = stream[kStream];
  if (closeQueuedOrInFlight(stream) || state === 'closed') {
    return resolvedWith(undefined);
  }
  if (state === 'errored') return promiseReject(storedError);
  return writerClose(writer);
}

function writerRelease(writer) {
  const data = writer[kWriter];
  const { stream } = data;
  const released = invalidState('Writer has been released');
  ensureReadyRejected(writer, released);
  ensureClosedRejected(writer, released);
  stream[kStream].writer = undefined;
  data.stream = undefined;
}

function writerWrite(writer, chunk) {
  const data = writer[kWriter];
  const { stream } = data;
  const { controller } = stream[kStream];
  const size = controllerChunkSize(controller, chunk);
  // The size function is the program's: it may have released the writer.
  if (stream !== data.stream) return promiseReject(notBound());
  const { state, storedError } = stream[kStream];
  if (state === 'errored') return promiseReject(storedError);
  if (closeQueuedOrInFlight(stream) || state === 'closed') {
    return promiseReject(invalidState('WritableStream is closed'));
  }
  if (state === 'erroring') return promiseReject(storedError);
  const promise = addWriteRequest(stream);
  controllerWrite(controller, chunk, size);
  return promise;
}

class WritableStreamDefaultWriter {
  constructor(stream) {
    if (!isWritableStream(stream)) {
      throw new codes.ERR_INVALID_ARG_TYPE('stream', 'WritableStream', stream);
    }
    if (isWritableStreamLocked(stream)) {
      throw invalidState('WritableStream is locked');
    }
    const data = stream[kStream];
    const writer = { stream, ready: undefined, closed: undefined };
    this[kWriter] = writer;
    data.writer = this;
    if (data.state === 'writable') {
      writer.ready = !closeQueuedOrInFlight(stream) && data.backpressure
        ? deferred() : resolvedDeferred();
      writer.closed = deferred();
    } else if (data.state === 'erroring') {
      writer.ready = rejectedDeferred(data.storedError);
      writer.closed = deferred();
    } else if (data.state === 'closed') {
      writer.ready = resolvedDeferred();
      writer.closed = resolvedDeferred();
    } else {
      writer.ready = rejectedDeferred(data.storedError);
      writer.closed = rejectedDeferred(data.storedError);
    }
  }

  get closed() {
    if (!isWriter(this)) {
      return promiseReject(invalidThis('WritableStreamDefaultWriter'));
    }
    return this[kWriter].closed.promise;
  }

  get desiredSize() {
    if (!isWriter(this)) throw invalidThis('WritableStreamDefaultWriter');
    if (this[kWriter].stream === undefined) throw notBound();
    return writerDesiredSize(this);
  }

  get ready() {
    if (!isWriter(this)) {
      return promiseReject(invalidThis('WritableStreamDefaultWriter'));
    }
    return this[kWriter].ready.promise;
  }

  abort(reason = undefined) {
    if (!isWriter(this)) {
      return promiseReject(invalidThis('WritableStreamDefaultWriter'));
    }
    const { stream } = this[kWriter];
    if (stream === undefined) return promiseReject(notBound());
    return writableStreamAbort(stream, reason);
  }

  close() {
    if (!isWriter(this)) {
      return promiseReject(invalidThis('WritableStreamDefaultWriter'));
    }
    const { stream } = this[kWriter];
    if (stream === undefined) return promiseReject(notBound());
    if (closeQueuedOrInFlight(stream)) {
      return promiseReject(invalidState('Failure to close WritableStream'));
    }
    return writerClose(this);
  }

  releaseLock() {
    if (!isWriter(this)) throw invalidThis('WritableStreamDefaultWriter');
    if (this[kWriter].stream !== undefined) writerRelease(this);
  }

  write(chunk = undefined) {
    if (!isWriter(this)) {
      return promiseReject(invalidThis('WritableStreamDefaultWriter'));
    }
    if (this[kWriter].stream === undefined) return promiseReject(notBound());
    return writerWrite(this, chunk);
  }

  [customInspect](depth, options) {
    if (!isWriter(this)) throw invalidThis('WritableStreamDefaultWriter');
    const data = this[kWriter];
    return inspectAs(this, {
      stream: data.stream,
      close: data.closed.promise,
      ready: data.ready.promise,
      desiredSize: data.stream === undefined ? null : writerDesiredSize(this),
    }, depth, options);
  }
}
defineInterface(WritableStreamDefaultWriter, 'WritableStreamDefaultWriter', [
  'closed', 'desiredSize', 'ready', 'abort', 'close', 'releaseLock', 'write',
]);

// ------------------------------------------------------------------------
// The controller

function checkController(value) {
  if (value === null || typeof value !== 'object' || !(kController in value)) {
    throw invalidThis('WritableStreamDefaultController');
  }
}

class WritableStreamDefaultController {
  constructor(token = undefined) {
    if (token !== kConstruct) throw illegalConstructor();
    this[kController] = {
      __proto__: null,
      stream: undefined,
      abortController: undefined,
      abort: undefined,
    };
  }

  get signal() {
    checkController(this);
    const data = this[kController];
    if (data.abortController === undefined) {
      // Made on first use: most sinks never look.
      const { AbortController } = require('internal/abort_controller');
      data.abortController = new AbortController();
      if (data.abort !== undefined) data.abortController.abort(data.abort.reason);
    }
    return data.abortController.signal;
  }

  error(error = undefined) {
    checkController(this);
    if (this[kController].stream[kStream].state !== 'writable') return;
    controllerError(this, error);
  }

  [kAbortSteps](reason) {
    const result = this[kController].abortAlgorithm(reason);
    controllerClearAlgorithms(this);
    return result;
  }

  [kErrorSteps]() {
    resetQueue(this[kController]);
  }

  [customInspect](depth, options) {
    checkController(this);
    return inspectAs(
      this, { stream: this[kController].stream }, depth, options);
  }
}
defineInterface(WritableStreamDefaultController,
                'WritableStreamDefaultController', ['signal', 'error']);

function signalAbort(controller, reason) {
  const data = controller[kController];
  if (data.abort !== undefined) return;
  data.abort = { reason };
  if (data.abortController !== undefined) data.abortController.abort(reason);
}

function setUpController(
  stream, controller, start, write, close, abort, highWaterMark, size) {
  const data = controller[kController];
  data.stream = stream;
  stream[kStream].controller = controller;
  resetQueue(data);
  data.started = false;
  data.sizeAlgorithm = size;
  data.highWaterMark = highWaterMark;
  data.writeAlgorithm = write;
  data.closeAlgorithm = close;
  data.abortAlgorithm = abort;
  updateBackpressure(stream, controllerBackpressure(controller));
  const started = resolvedWith(start(controller));
  upon(started, () => {
    data.started = true;
    advanceQueueIfNeeded(controller);
  }, (reason) => {
    data.started = true;
    dealWithRejection(stream, reason);
  });
}

function setUpControllerFromSink(stream, sink, highWaterMark, size) {
  const controller = new WritableStreamDefaultController(kConstruct);
  const start = optionalFunction(sink.start, 'sink.start');
  const write = optionalFunction(sink.write, 'sink.write');
  const close = optionalFunction(sink.close, 'sink.close');
  const abort = optionalFunction(sink.abort, 'sink.abort');
  setUpController(
    stream, controller,
    start === undefined ? noop : (c) => ReflectApply(start, sink, [c]),
    write === undefined
      ? () => resolvedWith(undefined)
      : (chunk) => promiseCall(write, sink, [chunk, controller]),
    close === undefined
      ? () => resolvedWith(undefined)
      : () => promiseCall(close, sink, []),
    abort === undefined
      ? () => resolvedWith(undefined)
      : (reason) => promiseCall(abort, sink, [reason]),
    highWaterMark, size);
}

function controllerClearAlgorithms(controller) {
  const data = controller[kController];
  data.writeAlgorithm = undefined;
  data.closeAlgorithm = undefined;
  data.abortAlgorithm = undefined;
  data.sizeAlgorithm = undefined;
}

function controllerClose(controller) {
  enqueueValueWithSize(controller[kController], kCloseSentinel, 0);
  advanceQueueIfNeeded(controller);
}

function controllerChunkSize(controller, chunk) {
  const data = controller[kController];
  if (data.sizeAlgorithm === undefined) return 1;
  try {
    return data.sizeAlgorithm(chunk);
  } catch (error) {
    controllerErrorIfNeeded(controller, error);
    return 1;
  }
}

function controllerDesiredSize(controller) {
  const data = controller[kController];
  return data.highWaterMark - data.queueTotalSize;
}

function controllerBackpressure(controller) {
  return controllerDesiredSize(controller) <= 0;
}

function controllerWrite(controller, chunk, size) {
  const data = controller[kController];
  try {
    enqueueValueWithSize(data, chunk, size);
  } catch (error) {
    controllerErrorIfNeeded(controller, error);
    return;
  }
  const { stream } = data;
  if (!closeQueuedOrInFlight(stream) && stream[kStream].state === 'writable') {
    updateBackpressure(stream, controllerBackpressure(controller));
  }
  advanceQueueIfNeeded(controller);
}

function advanceQueueIfNeeded(controller) {
  const data = controller[kController];
  const { stream } = data;
  if (!data.started) return;
  const state = stream[kStream];
  if (state.inFlightWriteRequest !== undefined) return;
  if (state.state === 'erroring') {
    finishErroring(stream);
    return;
  }
  if (data.queue.length === 0) return;
  const { value } = data.queue.peek();
  if (value === kCloseSentinel) processClose(controller);
  else processWrite(controller, value);
}

function controllerErrorIfNeeded(controller, error) {
  if (controller[kController].stream[kStream].state === 'writable') {
    controllerError(controller, error);
  }
}

function controllerError(controller, error) {
  const { stream } = controller[kController];
  controllerClearAlgorithms(controller);
  startErroring(stream, error);
}

function processClose(controller) {
  const data = controller[kController];
  const { stream } = data;
  const state = stream[kStream];
  state.inFlightCloseRequest = state.closeRequest;
  state.closeRequest = undefined;
  dequeueValue(data);
  const result = data.closeAlgorithm();
  controllerClearAlgorithms(controller);
  upon(result, () => finishInFlightClose(stream),
       (reason) => finishInFlightCloseWithError(stream, reason));
}

function processWrite(controller, chunk) {
  const data = controller[kController];
  const { stream } = data;
  const state = stream[kStream];
  state.inFlightWriteRequest = state.writeRequests.shift();
  const result = data.writeAlgorithm(chunk);
  upon(result, () => {
    finishInFlightWrite(stream);
    const current = state.state;
    dequeueValue(data);
    if (!closeQueuedOrInFlight(stream) && current === 'writable') {
      updateBackpressure(stream, controllerBackpressure(controller));
    }
    advanceQueueIfNeeded(controller);
  }, (reason) => {
    if (state.state === 'writable') controllerClearAlgorithms(controller);
    finishInFlightWriteWithError(stream, reason);
  });
}

module.exports = {
  WritableStream,
  WritableStreamDefaultController,
  WritableStreamDefaultWriter,
  // For piping, transforms and the bridges.
  closeQueuedOrInFlight,
  controllerErrorIfNeeded,
  createWritableStream,
  isWritableStream,
  isWritableStreamLocked,
  writableStreamAbort,
  writerCloseWithErrorPropagation,
  writerRelease,
  writerWrite,
  kStream,
  kWriter,
};
