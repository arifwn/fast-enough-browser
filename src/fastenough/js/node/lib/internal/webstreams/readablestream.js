// ReadableStream, its two readers and two controllers, tee and from
// (`internal/webstreams/readablestream`), written from the Streams Standard.
// The function names follow its abstract operations. Piping is in
// internal/webstreams/pipe, loaded when first asked for.
//
// Nothing here recurses with the data: a chunk moves on by a promise
// reaction or a loop, never by one read calling the next.
'use strict';

const { inspect } = require('internal/util/inspect');
const {
  codes,
  AsyncIteratorPrototype,
  ObjectCreate,
  ObjectDefineProperty,
  Queue,
  RangeErrorCtor,
  TypeErrorCtor,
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
  promiseThen,
  readStrategy,
  rejectedHandled,
  resetQueue,
  resolvedWith,
  sizeAlgorithmOf,
  sizeOne,
  toDictionary,
  toSource,
  toUnsigned,
  uncurry,
  upon,
  withResolvers,
} = require('internal/webstreams/util');

const { apply: ReflectApply } = Reflect;
const { min: MathMin } = Math;
const { isView: isArrayBufferView } = ArrayBuffer;
const ArrayBufferCtor = ArrayBuffer;
const Uint8ArrayCtor = Uint8Array;
const DataViewCtor = DataView;
const SymbolIterator = Symbol.iterator;
const SymbolAsyncIterator = Symbol.asyncIterator;
const PromiseCtor = Promise;
const { getOwnPropertyDescriptor, getPrototypeOf } = Object;
const transferBuffer = uncurry(ArrayBuffer.prototype.transfer);
const sliceBuffer = uncurry(ArrayBuffer.prototype.slice);
const getDetached = uncurry(
  getOwnPropertyDescriptor(ArrayBuffer.prototype, 'detached').get);
const TypedArrayPrototype = getPrototypeOf(Uint8Array.prototype);
const typedArrayName = uncurry(getOwnPropertyDescriptor(
  TypedArrayPrototype, Symbol.toStringTag).get);
const typedArraySet = uncurry(TypedArrayPrototype.set);
const viewConstructors = {
  __proto__: null,
  Int8Array, Uint8Array, Uint8ClampedArray, Int16Array, Uint16Array,
  Int32Array, Uint32Array, BigInt64Array, BigUint64Array, Float32Array,
  Float64Array, Float16Array: globalThis.Float16Array,
};

const kStream = Symbol('kStream');
const kReader = Symbol('kReader');
const kController = Symbol('kController');
const kByobRequest = Symbol('kByobRequest');
// An iterator's state is kept aside: inspect would show a symbol property.
const iterators = new WeakMap();
const iteratorState = uncurry(WeakMap.prototype.get);
const setIteratorState = uncurry(WeakMap.prototype.set);
// The controllers' [[CancelSteps]], [[PullSteps]] and [[ReleaseSteps]].
const kCancelSteps = Symbol('kCancelSteps');
const kPullSteps = Symbol('kPullSteps');
const kReleaseSteps = Symbol('kReleaseSteps');

// Buffers Node keeps in its pool are shared by many Buffers: detaching one
// would empty the others. Node refuses them; this copies the bytes instead.
let BufferCtor;
function mayBePooled(view) {
  BufferCtor ??= require('buffer').Buffer;
  return view instanceof BufferCtor &&
    view.buffer.byteLength === BufferCtor.poolSize &&
    view.byteLength < BufferCtor.poolSize >>> 1;
}

// ------------------------------------------------------------------------
// The stream

function initializeReadableStream(stream) {
  stream[kStream] = {
    state: 'readable',
    reader: undefined,
    storedError: undefined,
    disturbed: false,
    controller: undefined,
  };
}

function isReadableStream(value) {
  return value !== null && typeof value === 'object' && kStream in value;
}

function checkStream(value) {
  if (!isReadableStream(value)) throw invalidThis('ReadableStream');
}

function isReadableStreamLocked(stream) {
  return stream[kStream].reader !== undefined;
}

class ReadableStream {
  constructor(source = {}, strategy = {}) {
    if (source === kConstruct) {
      initializeReadableStream(this);
      return;
    }
    const dictionary = toSource(source, 'source');
    const rawStrategy = readStrategy(strategy);
    const type = dictionary.type;
    const typeName = type === undefined ? undefined : `${type}`;
    if (typeName !== undefined && typeName !== 'bytes') {
      throw new codes.ERR_INVALID_ARG_VALUE('source.type', type);
    }
    initializeReadableStream(this);
    if (typeName === 'bytes') {
      if (rawStrategy.size !== undefined) {
        throw new codes.ERR_INVALID_ARG_VALUE.RangeError(
          'strategy.size', inspect(rawStrategy.size));
      }
      setUpByteControllerFromSource(
        this, dictionary, highWaterMarkOf(rawStrategy, 0));
    } else {
      const size = sizeAlgorithmOf(rawStrategy);
      setUpDefaultControllerFromSource(
        this, dictionary, highWaterMarkOf(rawStrategy, 1), size);
    }
  }

  get locked() {
    checkStream(this);
    return isReadableStreamLocked(this);
  }

  cancel(reason = undefined) {
    if (!isReadableStream(this)) {
      return promiseReject(invalidThis('ReadableStream'));
    }
    if (isReadableStreamLocked(this)) {
      return promiseReject(invalidState('ReadableStream is locked'));
    }
    return readableStreamCancel(this, reason);
  }

  getReader(options = undefined) {
    checkStream(this);
    const dictionary = toDictionary(options, 'options');
    const mode = dictionary.mode;
    if (mode === undefined) return new ReadableStreamDefaultReader(this);
    if (`${mode}` !== 'byob') {
      throw new codes.ERR_INVALID_ARG_VALUE('options.mode', mode);
    }
    return new ReadableStreamBYOBReader(this);
  }

  pipeThrough(transform, options = undefined) {
    checkStream(this);
    return require('internal/webstreams/pipe').pipeThrough(this, transform, options);
  }

  pipeTo(destination, options = undefined) {
    if (!isReadableStream(this)) {
      return promiseReject(invalidThis('ReadableStream'));
    }
    try {
      return require('internal/webstreams/pipe').pipeTo(this, destination, options);
    } catch (error) {
      return promiseReject(error);
    }
  }

  tee() {
    checkStream(this);
    if (isReadableStreamLocked(this)) {
      throw invalidState('ReadableStream is locked');
    }
    const controller = this[kStream].controller;
    return isByteController(controller)
      ? readableByteStreamTee(this) : readableStreamDefaultTee(this);
  }

  values(options = undefined) {
    checkStream(this);
    const dictionary = toDictionary(options, 'options');
    const preventCancel = !!dictionary.preventCancel;
    if (isReadableStreamLocked(this)) {
      throw invalidState('ReadableStream is locked');
    }
    return createAsyncIterator(this, preventCancel);
  }

  static from(iterable) {
    return readableStreamFrom(iterable);
  }

  [customInspect](depth, options) {
    checkStream(this);
    const state = this[kStream];
    return inspectAs(this, {
      locked: isReadableStreamLocked(this),
      state: state.state,
      supportsBYOB: isByteController(state.controller),
    }, depth, options);
  }
}
defineInterface(ReadableStream, 'ReadableStream', [
  'locked', 'cancel', 'getReader', 'pipeThrough', 'pipeTo', 'tee', 'values',
]);
ObjectDefineProperty(ReadableStream.prototype, SymbolAsyncIterator, {
  configurable: true, writable: true, value: ReadableStream.prototype.values,
});
ObjectDefineProperty(ReadableStream, 'from', { enumerable: true });

function createReadableStream(start, pull, cancel, highWaterMark = 1, size = sizeOne) {
  const stream = new ReadableStream(kConstruct);
  const controller = new ReadableStreamDefaultController(kConstruct);
  setUpDefaultController(
    stream, controller, start, pull, cancel, highWaterMark, size);
  return stream;
}

function createReadableByteStream(start, pull, cancel) {
  const stream = new ReadableStream(kConstruct);
  const controller = new ReadableByteStreamController(kConstruct);
  setUpByteController(stream, controller, start, pull, cancel, 0, undefined);
  return stream;
}

function readableStreamCancel(stream, reason) {
  const state = stream[kStream];
  state.disturbed = true;
  if (state.state === 'closed') return resolvedWith(undefined);
  if (state.state === 'errored') return promiseReject(state.storedError);
  readableStreamClose(stream);
  const { reader } = state;
  if (reader !== undefined && isByobReader(reader)) {
    const requests = reader[kReader].requests;
    reader[kReader].requests = new Queue();
    while (requests.length > 0) requests.shift().closeSteps(undefined);
  }
  return promiseThen(state.controller[kCancelSteps](reason), noop);
}

function readableStreamClose(stream) {
  const state = stream[kStream];
  state.state = 'closed';
  const { reader } = state;
  if (reader === undefined) return;
  reader[kReader].closed.resolve(undefined);
  if (isDefaultReader(reader)) {
    const requests = reader[kReader].requests;
    reader[kReader].requests = new Queue();
    while (requests.length > 0) requests.shift().closeSteps();
  }
}

function readableStreamError(stream, error) {
  const state = stream[kStream];
  state.state = 'errored';
  state.storedError = error;
  const { reader } = state;
  if (reader === undefined) return;
  reader[kReader].closed.reject(error);
  markHandled(reader[kReader].closed.promise);
  errorRequests(reader, error);
}

function errorRequests(reader, error) {
  const requests = reader[kReader].requests;
  reader[kReader].requests = new Queue();
  while (requests.length > 0) requests.shift().errorSteps(error);
}

function fulfillReadRequest(stream, chunk, done) {
  const request = stream[kStream].reader[kReader].requests.shift();
  if (done) request.closeSteps(chunk);
  else request.chunkSteps(chunk);
}

function numReadRequests(stream) {
  return stream[kStream].reader[kReader].requests.length;
}

function addReadRequest(stream, request) {
  stream[kStream].reader[kReader].requests.push(request);
}

function hasDefaultReader(stream) {
  const { reader } = stream[kStream];
  return reader !== undefined && isDefaultReader(reader);
}

function hasByobReader(stream) {
  const { reader } = stream[kStream];
  return reader !== undefined && isByobReader(reader);
}

// ------------------------------------------------------------------------
// Readers

function isDefaultReader(value) {
  return value !== null && typeof value === 'object' && kReader in value &&
    !value[kReader].byob;
}

function isByobReader(value) {
  return value !== null && typeof value === 'object' && kReader in value &&
    value[kReader].byob;
}

function initializeReader(reader, stream, byob) {
  const state = stream[kStream];
  const closed = withResolvers();
  reader[kReader] = { byob, stream, closed, requests: new Queue() };
  state.reader = reader;
  if (state.state === 'closed') {
    closed.resolve(undefined);
  } else if (state.state === 'errored') {
    closed.reject(state.storedError);
    markHandled(closed.promise);
  }
}

function readerGenericCancel(reader, reason) {
  return readableStreamCancel(reader[kReader].stream, reason);
}

function readerGenericRelease(reader) {
  const data = reader[kReader];
  const { stream } = data;
  const state = stream[kStream];
  if (state.state !== 'readable') data.closed = withResolvers();
  data.closed.reject(invalidState('Reader released'));
  markHandled(data.closed.promise);
  state.controller[kReleaseSteps]();
  state.reader = undefined;
  data.stream = undefined;
}

function releaseReader(reader) {
  readerGenericRelease(reader);
  errorRequests(reader, invalidState('Releasing reader'));
}

function notAttached() {
  return invalidState('The reader is not attached to a stream');
}

function defaultReaderRead(reader, request) {
  const { stream } = reader[kReader];
  const state = stream[kStream];
  state.disturbed = true;
  if (state.state === 'closed') request.closeSteps();
  else if (state.state === 'errored') request.errorSteps(state.storedError);
  else state.controller[kPullSteps](request);
}

// The read request of `read()`: a promise of an iterator result.
function promiseReadRequest() {
  const { promise, resolve, reject } = withResolvers();
  return {
    promise,
    chunkSteps: (value) => resolve({ value, done: false }),
    closeSteps: (value) => resolve({ value, done: true }),
    errorSteps: reject,
  };
}

class ReadableStreamDefaultReader {
  constructor(stream) {
    if (!isReadableStream(stream)) {
      throw new codes.ERR_INVALID_ARG_TYPE('stream', 'ReadableStream', stream);
    }
    if (isReadableStreamLocked(stream)) {
      throw invalidState('ReadableStream is locked');
    }
    initializeReader(this, stream, false);
  }

  read() {
    if (!isDefaultReader(this)) {
      return promiseReject(invalidThis('ReadableStreamDefaultReader'));
    }
    if (this[kReader].stream === undefined) return promiseReject(notAttached());
    const request = promiseReadRequest();
    defaultReaderRead(this, request);
    return request.promise;
  }

  releaseLock() {
    if (!isDefaultReader(this)) {
      throw invalidThis('ReadableStreamDefaultReader');
    }
    if (this[kReader].stream !== undefined) releaseReader(this);
  }

  get closed() {
    if (!isDefaultReader(this)) {
      return promiseReject(invalidThis('ReadableStreamDefaultReader'));
    }
    return this[kReader].closed.promise;
  }

  cancel(reason = undefined) {
    if (!isDefaultReader(this)) {
      return promiseReject(invalidThis('ReadableStreamDefaultReader'));
    }
    if (this[kReader].stream === undefined) return promiseReject(notAttached());
    return readerGenericCancel(this, reason);
  }

  [customInspect](depth, options) {
    if (!isDefaultReader(this)) {
      throw invalidThis('ReadableStreamDefaultReader');
    }
    const data = this[kReader];
    return inspectAs(this, {
      stream: data.stream,
      readRequests: data.requests.length,
      close: data.closed.promise,
    }, depth, options);
  }
}
defineInterface(ReadableStreamDefaultReader, 'ReadableStreamDefaultReader',
                ['read', 'releaseLock', 'closed', 'cancel']);

class ReadableStreamBYOBReader {
  constructor(stream) {
    if (!isReadableStream(stream)) {
      throw new codes.ERR_INVALID_ARG_TYPE('stream', 'ReadableStream', stream);
    }
    if (isReadableStreamLocked(stream)) {
      throw invalidState('ReadableStream is locked');
    }
    if (!isByteController(stream[kStream].controller)) {
      // An object, so that the message has the stream as inspect shows it.
      throw new codes.ERR_INVALID_ARG_VALUE(
        'stream', { toString: () => inspect(stream) }, 'must be a byte stream');
    }
    initializeReader(this, stream, true);
  }

  read(view, options = undefined) {
    if (!isByobReader(this)) {
      return promiseReject(invalidThis('ReadableStreamBYOBReader'));
    }
    let min = 1;
    try {
      if (!isArrayBufferView(view)) {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'view', ['Buffer', 'TypedArray', 'DataView'], view);
      }
      const dictionary = toDictionary(options, 'options');
      if (view.byteLength === 0 || view.buffer.byteLength === 0 ||
          getDetached(view.buffer)) {
        throw invalidState('View or Viewed ArrayBuffer is zero-length or detached');
      }
      const rawMin = dictionary.min;
      if (rawMin !== undefined) {
        if (typeof rawMin !== 'number') {
          throw new codes.ERR_INVALID_ARG_TYPE('options.min', 'number', rawMin);
        }
        min = toUnsigned(rawMin < 0 ? 0 : rawMin, 'options.min');
        if (min === 0) {
          throw new codes.ERR_INVALID_ARG_VALUE(
            'options.min', rawMin, 'must be greater than 0');
        }
        const isDataView = typedArrayName(view) === undefined;
        const length = isDataView ? view.byteLength : view.length;
        if (min > length) {
          throw new codes.ERR_OUT_OF_RANGE(
            'options.min',
            `<= view.${isDataView ? 'byteLength' : 'length'}`, rawMin);
        }
      }
    } catch (error) {
      return promiseReject(error);
    }
    if (this[kReader].stream === undefined) return promiseReject(notAttached());
    const request = promiseReadRequest();
    byobReaderRead(this, view, min, request);
    return request.promise;
  }

  releaseLock() {
    if (!isByobReader(this)) throw invalidThis('ReadableStreamBYOBReader');
    if (this[kReader].stream !== undefined) releaseReader(this);
  }

  get closed() {
    if (!isByobReader(this)) {
      return promiseReject(invalidThis('ReadableStreamBYOBReader'));
    }
    return this[kReader].closed.promise;
  }

  cancel(reason = undefined) {
    if (!isByobReader(this)) {
      return promiseReject(invalidThis('ReadableStreamBYOBReader'));
    }
    if (this[kReader].stream === undefined) return promiseReject(notAttached());
    return readerGenericCancel(this, reason);
  }

  [customInspect](depth, options) {
    if (!isByobReader(this)) throw invalidThis('ReadableStreamBYOBReader');
    const data = this[kReader];
    return inspectAs(this, {
      stream: data.stream,
      readIntoRequests: data.requests.length,
      close: data.closed.promise,
    }, depth, options);
  }
}
defineInterface(ReadableStreamBYOBReader, 'ReadableStreamBYOBReader',
                ['read', 'releaseLock', 'closed', 'cancel']);

function byobReaderRead(reader, view, min, request) {
  const { stream } = reader[kReader];
  const state = stream[kStream];
  state.disturbed = true;
  if (state.state === 'errored') request.errorSteps(state.storedError);
  else byteControllerPullInto(state.controller, view, min, request);
}

// ------------------------------------------------------------------------
// The default controller

function isDefaultController(value) {
  return value !== null && typeof value === 'object' && kController in value &&
    !value[kController].byte;
}

function checkDefaultController(value) {
  if (!isDefaultController(value)) {
    throw invalidThis('ReadableStreamDefaultController');
  }
}

class ReadableStreamDefaultController {
  constructor(token = undefined) {
    if (token !== kConstruct) throw illegalConstructor();
    // No prototype: a program may give Object.prototype setters.
    this[kController] = { __proto__: null, byte: false };
  }

  get desiredSize() {
    checkDefaultController(this);
    return defaultControllerDesiredSize(this);
  }

  close() {
    checkDefaultController(this);
    if (!defaultControllerCanCloseOrEnqueue(this)) {
      throw invalidState('Controller is already closed');
    }
    defaultControllerClose(this);
  }

  enqueue(chunk = undefined) {
    checkDefaultController(this);
    if (!defaultControllerCanCloseOrEnqueue(this)) {
      throw invalidState('Controller is already closed');
    }
    defaultControllerEnqueue(this, chunk);
  }

  error(error = undefined) {
    checkDefaultController(this);
    defaultControllerError(this, error);
  }

  [kCancelSteps](reason) {
    const data = this[kController];
    resetQueue(data);
    const result = data.cancelAlgorithm(reason);
    defaultControllerClearAlgorithms(this);
    return result;
  }

  [kPullSteps](request) {
    const data = this[kController];
    const { stream } = data;
    if (data.queue.length > 0) {
      const chunk = dequeueValue(data);
      if (data.closeRequested && data.queue.length === 0) {
        defaultControllerClearAlgorithms(this);
        readableStreamClose(stream);
      } else {
        defaultControllerCallPullIfNeeded(this);
      }
      request.chunkSteps(chunk);
    } else {
      addReadRequest(stream, request);
      defaultControllerCallPullIfNeeded(this);
    }
  }

  [kReleaseSteps]() {}

  [customInspect](depth, options) {
    checkDefaultController(this);
    return inspectAs(this, {}, depth, options);
  }
}
defineInterface(ReadableStreamDefaultController,
                'ReadableStreamDefaultController',
                ['desiredSize', 'close', 'enqueue', 'error']);

function setUpDefaultController(
  stream, controller, start, pull, cancel, highWaterMark, size) {
  const data = controller[kController];
  data.stream = stream;
  resetQueue(data);
  data.started = false;
  data.closeRequested = false;
  data.pullAgain = false;
  data.pulling = false;
  data.sizeAlgorithm = size;
  data.highWaterMark = highWaterMark;
  data.pullAlgorithm = pull;
  data.cancelAlgorithm = cancel;
  stream[kStream].controller = controller;
  startController(controller, start, defaultControllerCallPullIfNeeded,
                  defaultControllerError);
}

function startController(controller, start, callPullIfNeeded, error) {
  const data = controller[kController];
  const started = resolvedWith(start(controller));
  upon(started, () => {
    data.started = true;
    callPullIfNeeded(controller);
  }, (reason) => error(controller, reason));
}

function setUpDefaultControllerFromSource(stream, source, highWaterMark, size) {
  const controller = new ReadableStreamDefaultController(kConstruct);
  const start = optionalFunction(source.start, 'source.start');
  const pull = optionalFunction(source.pull, 'source.pull');
  const cancel = optionalFunction(source.cancel, 'source.cancel');
  setUpDefaultController(
    stream, controller,
    start === undefined
      ? noop : (c) => ReflectApply(start, source, [c]),
    pull === undefined
      ? () => resolvedWith(undefined)
      : () => promiseCall(pull, source, [controller]),
    cancel === undefined
      ? () => resolvedWith(undefined)
      : (reason) => promiseCall(cancel, source, [reason]),
    highWaterMark, size);
}

function defaultControllerClearAlgorithms(controller) {
  const data = controller[kController];
  data.pullAlgorithm = undefined;
  data.cancelAlgorithm = undefined;
  data.sizeAlgorithm = undefined;
}

function callPullIfNeeded(controller, shouldPull, error) {
  const data = controller[kController];
  if (!shouldPull(controller)) return;
  if (data.pulling) {
    data.pullAgain = true;
    return;
  }
  data.pulling = true;
  upon(data.pullAlgorithm(), () => {
    data.pulling = false;
    if (data.pullAgain) {
      data.pullAgain = false;
      callPullIfNeeded(controller, shouldPull, error);
    }
  }, (reason) => error(controller, reason));
}

function defaultControllerCallPullIfNeeded(controller) {
  callPullIfNeeded(controller, defaultControllerShouldCallPull,
                   defaultControllerError);
}

function defaultControllerShouldCallPull(controller) {
  const data = controller[kController];
  const { stream } = data;
  if (!defaultControllerCanCloseOrEnqueue(controller)) return false;
  if (!data.started) return false;
  if (isReadableStreamLocked(stream) && hasDefaultReader(stream) &&
      numReadRequests(stream) > 0) return true;
  return defaultControllerDesiredSize(controller) > 0;
}

function defaultControllerCanCloseOrEnqueue(controller) {
  const data = controller[kController];
  return !data.closeRequested && data.stream[kStream].state === 'readable';
}

function defaultControllerDesiredSize(controller) {
  const data = controller[kController];
  const { state } = data.stream[kStream];
  if (state === 'errored') return null;
  if (state === 'closed') return 0;
  return data.highWaterMark - data.queueTotalSize;
}

function defaultControllerClose(controller) {
  if (!defaultControllerCanCloseOrEnqueue(controller)) return;
  const data = controller[kController];
  data.closeRequested = true;
  if (data.queue.length === 0) {
    defaultControllerClearAlgorithms(controller);
    readableStreamClose(data.stream);
  }
}

function defaultControllerEnqueue(controller, chunk) {
  if (!defaultControllerCanCloseOrEnqueue(controller)) return;
  const data = controller[kController];
  const { stream } = data;
  if (isReadableStreamLocked(stream) && hasDefaultReader(stream) &&
      numReadRequests(stream) > 0) {
    fulfillReadRequest(stream, chunk, false);
  } else {
    try {
      const size = data.sizeAlgorithm(chunk);
      enqueueValueWithSize(data, chunk, size);
    } catch (error) {
      defaultControllerError(controller, error);
      throw error;
    }
  }
  defaultControllerCallPullIfNeeded(controller);
}

function defaultControllerError(controller, error) {
  const data = controller[kController];
  if (data.stream[kStream].state !== 'readable') return;
  resetQueue(data);
  defaultControllerClearAlgorithms(controller);
  readableStreamError(data.stream, error);
}

// ------------------------------------------------------------------------
// The byte controller and its BYOB request

function isByteController(value) {
  return value !== null && typeof value === 'object' &&
    kController in value && value[kController].byte;
}

function checkByteController(value) {
  if (value === null || typeof value !== 'object' || !(kController in value) ||
      !value[kController].byte) {
    throw invalidThis('ReadableByteStreamController');
  }
}

class ReadableByteStreamController {
  constructor(token = undefined) {
    if (token !== kConstruct) throw illegalConstructor();
    this[kController] = { __proto__: null, byte: true };
  }

  get byobRequest() {
    checkByteController(this);
    return byteControllerGetByobRequest(this);
  }

  get desiredSize() {
    checkByteController(this);
    return byteControllerDesiredSize(this);
  }

  close() {
    checkByteController(this);
    const data = this[kController];
    if (data.closeRequested) {
      throw invalidState('ReadableStream is already closed');
    }
    if (data.stream[kStream].state !== 'readable') {
      throw invalidState('ReadableStream is already closed');
    }
    byteControllerClose(this);
  }

  enqueue(chunk) {
    checkByteController(this);
    if (!isArrayBufferView(chunk)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'buffer', ['Buffer', 'TypedArray', 'DataView'], chunk);
    }
    if (chunk.byteLength === 0 || chunk.buffer.byteLength === 0) {
      throw invalidState('chunk ArrayBuffer is zero-length or detached');
    }
    const data = this[kController];
    if (data.closeRequested || data.stream[kStream].state !== 'readable') {
      throw invalidState('ReadableStream is already closed');
    }
    byteControllerEnqueue(this, chunk);
  }

  error(error = undefined) {
    checkByteController(this);
    byteControllerError(this, error);
  }

  [kCancelSteps](reason) {
    const data = this[kController];
    byteControllerClearPendingPullIntos(this);
    resetByteQueue(data);
    const result = data.cancelAlgorithm(reason);
    byteControllerClearAlgorithms(this);
    return result;
  }

  [kPullSteps](request) {
    const data = this[kController];
    const { stream } = data;
    if (data.queueTotalSize > 0) {
      byteControllerFillReadRequestFromQueue(this, request);
      return;
    }
    const size = data.autoAllocateChunkSize;
    if (size !== undefined) {
      let buffer;
      try {
        buffer = new ArrayBufferCtor(size);
      } catch (error) {
        request.errorSteps(error);
        return;
      }
      data.pendingPullIntos.push({
        buffer,
        bufferByteLength: size,
        byteOffset: 0,
        byteLength: size,
        bytesFilled: 0,
        minimumFill: 1,
        elementSize: 1,
        viewConstructor: Uint8ArrayCtor,
        readerType: 'default',
      });
    }
    addReadRequest(stream, request);
    byteControllerCallPullIfNeeded(this);
  }

  [kReleaseSteps]() {
    const data = this[kController];
    if (data.pendingPullIntos.length > 0) {
      const first = data.pendingPullIntos.peek();
      first.readerType = 'none';
      data.pendingPullIntos = new Queue();
      data.pendingPullIntos.push(first);
    }
  }

  [customInspect](depth, options) {
    checkByteController(this);
    return inspectAs(this, {}, depth, options);
  }
}
defineInterface(ReadableByteStreamController, 'ReadableByteStreamController',
                ['byobRequest', 'desiredSize', 'close', 'enqueue', 'error']);

class ReadableStreamBYOBRequest {
  constructor(token = undefined) {
    if (token !== kConstruct) throw illegalConstructor();
    this[kByobRequest] = { controller: undefined, view: null };
  }

  get view() {
    checkByobRequest(this);
    return this[kByobRequest].view;
  }

  respond(bytesWritten) {
    checkByobRequest(this);
    const written = toUnsigned(bytesWritten, 'bytesWritten');
    const { controller, view } = this[kByobRequest];
    if (controller === undefined) {
      throw invalidState('This BYOB request has been invalidated');
    }
    if (getDetached(view.buffer)) {
      throw invalidState('Viewed ArrayBuffer is detached');
    }
    byteControllerRespond(controller, written);
  }

  respondWithNewView(view) {
    checkByobRequest(this);
    const { controller } = this[kByobRequest];
    if (controller === undefined) {
      throw invalidState('This BYOB request has been invalidated');
    }
    if (!isArrayBufferView(view)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'view', ['Buffer', 'TypedArray', 'DataView'], view);
    }
    if (getDetached(view.buffer)) {
      throw invalidState('Viewed ArrayBuffer is detached');
    }
    byteControllerRespondWithNewView(controller, view);
  }

  [customInspect](depth, options) {
    checkByobRequest(this);
    const { view, controller } = this[kByobRequest];
    return inspectAs(this, { view, controller }, depth, options);
  }
}
defineInterface(ReadableStreamBYOBRequest, 'ReadableStreamBYOBRequest',
                ['view', 'respond', 'respondWithNewView']);

function checkByobRequest(value) {
  if (value === null || typeof value !== 'object' || !(kByobRequest in value)) {
    throw invalidThis('ReadableStreamBYOBRequest');
  }
}

function resetByteQueue(data) {
  data.queue = new Queue();
  data.queueTotalSize = 0;
}

function setUpByteController(
  stream, controller, start, pull, cancel, highWaterMark, autoAllocateChunkSize) {
  const data = controller[kController];
  data.stream = stream;
  data.pullAgain = false;
  data.pulling = false;
  data.byobRequest = null;
  resetByteQueue(data);
  data.closeRequested = false;
  data.started = false;
  data.highWaterMark = highWaterMark;
  data.pullAlgorithm = pull;
  data.cancelAlgorithm = cancel;
  data.autoAllocateChunkSize = autoAllocateChunkSize;
  data.pendingPullIntos = new Queue();
  stream[kStream].controller = controller;
  startController(controller, start, byteControllerCallPullIfNeeded,
                  byteControllerError);
}

function setUpByteControllerFromSource(stream, source, highWaterMark) {
  const controller = new ReadableByteStreamController(kConstruct);
  let autoAllocateChunkSize = source.autoAllocateChunkSize;
  const start = optionalFunction(source.start, 'source.start');
  const pull = optionalFunction(source.pull, 'source.pull');
  const cancel = optionalFunction(source.cancel, 'source.cancel');
  if (autoAllocateChunkSize !== undefined) {
    autoAllocateChunkSize = toUnsigned(
      autoAllocateChunkSize, 'source.autoAllocateChunkSize');
    if (autoAllocateChunkSize === 0) {
      throw new codes.ERR_INVALID_ARG_VALUE('source.autoAllocateChunkSize', 0);
    }
  }
  setUpByteController(
    stream, controller,
    start === undefined
      ? noop : (c) => ReflectApply(start, source, [c]),
    pull === undefined
      ? () => resolvedWith(undefined)
      : () => promiseCall(pull, source, [controller]),
    cancel === undefined
      ? () => resolvedWith(undefined)
      : (reason) => promiseCall(cancel, source, [reason]),
    highWaterMark, autoAllocateChunkSize);
}

function byteControllerClearAlgorithms(controller) {
  const data = controller[kController];
  data.pullAlgorithm = undefined;
  data.cancelAlgorithm = undefined;
}

function byteControllerCallPullIfNeeded(controller) {
  callPullIfNeeded(controller, byteControllerShouldCallPull, byteControllerError);
}

function byteControllerShouldCallPull(controller) {
  const data = controller[kController];
  const { stream } = data;
  if (stream[kStream].state !== 'readable') return false;
  if (data.closeRequested) return false;
  if (!data.started) return false;
  if (hasDefaultReader(stream) && numReadRequests(stream) > 0) return true;
  if (hasByobReader(stream) && numReadRequests(stream) > 0) return true;
  return byteControllerDesiredSize(controller) > 0;
}

function byteControllerDesiredSize(controller) {
  const data = controller[kController];
  const { state } = data.stream[kStream];
  if (state === 'errored') return null;
  if (state === 'closed') return 0;
  return data.highWaterMark - data.queueTotalSize;
}

function byteControllerInvalidateByobRequest(controller) {
  const data = controller[kController];
  if (data.byobRequest === null) return;
  const request = data.byobRequest[kByobRequest];
  request.controller = undefined;
  request.view = null;
  data.byobRequest = null;
}

function byteControllerClearPendingPullIntos(controller) {
  byteControllerInvalidateByobRequest(controller);
  controller[kController].pendingPullIntos = new Queue();
}

function byteControllerGetByobRequest(controller) {
  const data = controller[kController];
  if (data.byobRequest === null && data.pendingPullIntos.length > 0) {
    const first = data.pendingPullIntos.peek();
    const view = new Uint8ArrayCtor(
      first.buffer, first.byteOffset + first.bytesFilled,
      first.byteLength - first.bytesFilled);
    const request = new ReadableStreamBYOBRequest(kConstruct);
    request[kByobRequest].controller = controller;
    request[kByobRequest].view = view;
    data.byobRequest = request;
  }
  return data.byobRequest;
}

function byteControllerClose(controller) {
  const data = controller[kController];
  const { stream } = data;
  if (data.closeRequested || stream[kStream].state !== 'readable') return;
  if (data.queueTotalSize > 0) {
    data.closeRequested = true;
    return;
  }
  if (data.pendingPullIntos.length > 0) {
    const first = data.pendingPullIntos.peek();
    if (first.bytesFilled % first.elementSize !== 0) {
      const error = invalidState('Partial read');
      byteControllerError(controller, error);
      throw error;
    }
  }
  byteControllerClearAlgorithms(controller);
  readableStreamClose(stream);
}

function byteControllerEnqueue(controller, chunk) {
  const data = controller[kController];
  const { stream } = data;
  if (data.closeRequested || stream[kStream].state !== 'readable') return;
  const { byteLength } = chunk;
  let { buffer, byteOffset } = chunk;
  if (getDetached(buffer)) {
    throw invalidState('chunk ArrayBuffer is zero-length or detached');
  }
  let transferred;
  if (mayBePooled(chunk)) {
    transferred = sliceBuffer(buffer, byteOffset, byteOffset + byteLength);
    byteOffset = 0;
  } else {
    transferred = transferBuffer(buffer);
  }
  if (data.pendingPullIntos.length > 0) {
    const first = data.pendingPullIntos.peek();
    if (getDetached(first.buffer)) {
      throw invalidState('The BYOB request\'s buffer is detached');
    }
    byteControllerInvalidateByobRequest(controller);
    first.buffer = transferBuffer(first.buffer);
    if (first.readerType === 'none') {
      byteControllerEnqueueDetachedPullInto(controller, first);
    }
  }
  if (hasDefaultReader(stream)) {
    byteControllerProcessReadRequests(controller);
    if (numReadRequests(stream) === 0) {
      byteControllerEnqueueChunk(controller, transferred, byteOffset, byteLength);
    } else {
      if (data.pendingPullIntos.length > 0) {
        byteControllerShiftPendingPullInto(controller);
      }
      fulfillReadRequest(
        stream, new Uint8ArrayCtor(transferred, byteOffset, byteLength), false);
    }
  } else if (hasByobReader(stream)) {
    byteControllerEnqueueChunk(controller, transferred, byteOffset, byteLength);
    commitAll(stream, byteControllerProcessPullIntos(controller));
  } else {
    byteControllerEnqueueChunk(controller, transferred, byteOffset, byteLength);
  }
  byteControllerCallPullIfNeeded(controller);
}

function byteControllerEnqueueChunk(controller, buffer, byteOffset, byteLength) {
  const data = controller[kController];
  data.queue.push({ buffer, byteOffset, byteLength });
  data.queueTotalSize += byteLength;
}

function byteControllerEnqueueClonedChunk(controller, buffer, byteOffset, byteLength) {
  let clone;
  try {
    clone = sliceBuffer(buffer, byteOffset, byteOffset + byteLength);
  } catch (error) {
    byteControllerError(controller, error);
    throw error;
  }
  byteControllerEnqueueChunk(controller, clone, 0, byteLength);
}

function byteControllerEnqueueDetachedPullInto(controller, descriptor) {
  if (descriptor.bytesFilled > 0) {
    byteControllerEnqueueClonedChunk(
      controller, descriptor.buffer, descriptor.byteOffset, descriptor.bytesFilled);
  }
  byteControllerShiftPendingPullInto(controller);
}

function byteControllerError(controller, error) {
  const data = controller[kController];
  const { stream } = data;
  if (stream[kStream].state !== 'readable') return;
  byteControllerClearPendingPullIntos(controller);
  resetByteQueue(data);
  byteControllerClearAlgorithms(controller);
  readableStreamError(stream, error);
}

function byteControllerShiftPendingPullInto(controller) {
  return controller[kController].pendingPullIntos.shift();
}

function byteControllerFillPullInto(controller, descriptor) {
  const data = controller[kController];
  const maxBytesToCopy = MathMin(
    data.queueTotalSize, descriptor.byteLength - descriptor.bytesFilled);
  const maxBytesFilled = descriptor.bytesFilled + maxBytesToCopy;
  let remaining = maxBytesToCopy;
  let ready = false;
  const maxAligned = maxBytesFilled - (maxBytesFilled % descriptor.elementSize);
  if (maxAligned >= descriptor.minimumFill) {
    remaining = maxAligned - descriptor.bytesFilled;
    ready = true;
  }
  const { queue } = data;
  while (remaining > 0) {
    const head = queue.peek();
    const count = MathMin(remaining, head.byteLength);
    typedArraySet(
      new Uint8ArrayCtor(descriptor.buffer),
      new Uint8ArrayCtor(head.buffer, head.byteOffset, count),
      descriptor.byteOffset + descriptor.bytesFilled);
    if (head.byteLength === count) {
      queue.shift();
    } else {
      head.byteOffset += count;
      head.byteLength -= count;
    }
    data.queueTotalSize -= count;
    descriptor.bytesFilled += count;
    remaining -= count;
  }
  return ready;
}

function byteControllerFillReadRequestFromQueue(controller, request) {
  const data = controller[kController];
  const entry = data.queue.shift();
  data.queueTotalSize -= entry.byteLength;
  byteControllerHandleQueueDrain(controller);
  request.chunkSteps(
    new Uint8ArrayCtor(entry.buffer, entry.byteOffset, entry.byteLength));
}

function byteControllerHandleQueueDrain(controller) {
  const data = controller[kController];
  if (data.queueTotalSize === 0 && data.closeRequested) {
    byteControllerClearAlgorithms(controller);
    readableStreamClose(data.stream);
  } else {
    byteControllerCallPullIfNeeded(controller);
  }
}

// The descriptors the queue fills, taken off the pending list; the caller
// commits them after, so that nothing runs while the queue is half changed.
function byteControllerProcessPullIntos(controller) {
  const data = controller[kController];
  const filled = [];
  while (data.pendingPullIntos.length > 0) {
    if (data.queueTotalSize === 0) break;
    const descriptor = data.pendingPullIntos.peek();
    if (byteControllerFillPullInto(controller, descriptor)) {
      byteControllerShiftPendingPullInto(controller);
      filled.push(descriptor);
    }
  }
  return filled;
}

function commitAll(stream, descriptors) {
  for (let i = 0; i < descriptors.length; i++) {
    byteControllerCommitPullInto(stream, descriptors[i]);
  }
}

function byteControllerProcessReadRequests(controller) {
  const data = controller[kController];
  const { reader } = data.stream[kStream];
  while (reader[kReader].requests.length > 0) {
    if (data.queueTotalSize === 0) return;
    byteControllerFillReadRequestFromQueue(
      controller, reader[kReader].requests.shift());
  }
}

function byteControllerPullInto(controller, view, min, request) {
  const data = controller[kController];
  const { stream } = data;
  let elementSize = 1;
  let viewConstructor = DataViewCtor;
  const name = typedArrayName(view);
  if (name !== undefined) {
    viewConstructor = viewConstructors[name];
    elementSize = viewConstructor.BYTES_PER_ELEMENT;
  }
  const { byteOffset, byteLength } = view;
  let buffer;
  try {
    buffer = mayBePooled(view)
      ? sliceBuffer(view.buffer, 0) : transferBuffer(view.buffer);
  } catch (error) {
    request.errorSteps(error);
    return;
  }
  const descriptor = {
    buffer,
    bufferByteLength: buffer.byteLength,
    byteOffset,
    byteLength,
    bytesFilled: 0,
    minimumFill: min * elementSize,
    elementSize,
    viewConstructor,
    readerType: 'byob',
  };
  if (data.pendingPullIntos.length > 0) {
    data.pendingPullIntos.push(descriptor);
    addReadRequest(stream, request);
    return;
  }
  if (stream[kStream].state === 'closed') {
    request.closeSteps(new viewConstructor(descriptor.buffer, byteOffset, 0));
    return;
  }
  if (data.queueTotalSize > 0) {
    if (byteControllerFillPullInto(controller, descriptor)) {
      const filled = byteControllerConvertPullInto(descriptor);
      byteControllerHandleQueueDrain(controller);
      request.chunkSteps(filled);
      return;
    }
    if (data.closeRequested) {
      const error = invalidState('Partial read');
      byteControllerError(controller, error);
      request.errorSteps(error);
      return;
    }
  }
  data.pendingPullIntos.push(descriptor);
  addReadRequest(stream, request);
  byteControllerCallPullIfNeeded(controller);
}

function byteControllerConvertPullInto(descriptor) {
  const { viewConstructor, byteOffset, bytesFilled, elementSize } = descriptor;
  const buffer = transferBuffer(descriptor.buffer);
  return new viewConstructor(buffer, byteOffset, bytesFilled / elementSize);
}

function byteControllerCommitPullInto(stream, descriptor) {
  const done = stream[kStream].state === 'closed';
  const view = byteControllerConvertPullInto(descriptor);
  // Both readers keep their requests in the same place.
  fulfillReadRequest(stream, view, done);
}

function byteControllerRespondInternal(controller, bytesWritten) {
  const data = controller[kController];
  const first = data.pendingPullIntos.peek();
  byteControllerInvalidateByobRequest(controller);
  if (data.stream[kStream].state === 'closed') {
    byteControllerRespondInClosedState(controller, first);
  } else {
    byteControllerRespondInReadableState(controller, bytesWritten, first);
  }
  byteControllerCallPullIfNeeded(controller);
}

function byteControllerRespondInClosedState(controller, first) {
  const { stream } = controller[kController];
  if (first.readerType === 'none') byteControllerShiftPendingPullInto(controller);
  if (hasByobReader(stream)) {
    const filled = [];
    while (filled.length < numReadRequests(stream)) {
      filled.push(byteControllerShiftPendingPullInto(controller));
    }
    commitAll(stream, filled);
  }
}

function byteControllerRespondInReadableState(controller, bytesWritten, descriptor) {
  const { stream } = controller[kController];
  descriptor.bytesFilled += bytesWritten;
  if (descriptor.readerType === 'none') {
    byteControllerEnqueueDetachedPullInto(controller, descriptor);
    commitAll(stream, byteControllerProcessPullIntos(controller));
    return;
  }
  if (descriptor.bytesFilled < descriptor.minimumFill) return;
  byteControllerShiftPendingPullInto(controller);
  const remainder = descriptor.bytesFilled % descriptor.elementSize;
  if (remainder > 0) {
    const end = descriptor.byteOffset + descriptor.bytesFilled;
    byteControllerEnqueueClonedChunk(
      controller, descriptor.buffer, end - remainder, remainder);
  }
  descriptor.bytesFilled -= remainder;
  const filled = byteControllerProcessPullIntos(controller);
  byteControllerCommitPullInto(stream, descriptor);
  commitAll(stream, filled);
}

function byteControllerRespond(controller, bytesWritten) {
  const data = controller[kController];
  const first = data.pendingPullIntos.peek();
  if (data.stream[kStream].state === 'closed') {
    if (bytesWritten !== 0) {
      throw invalidState('bytesWritten must be 0 when the stream is closed');
    }
  } else {
    if (bytesWritten === 0) {
      throw invalidState('bytesWritten must be greater than 0');
    }
    if (first.bytesFilled + bytesWritten > first.byteLength) {
      throw new codes.ERR_INVALID_ARG_VALUE.RangeError(
        'bytesWritten', bytesWritten);
    }
  }
  first.buffer = transferBuffer(first.buffer);
  byteControllerRespondInternal(controller, bytesWritten);
}

function byteControllerRespondWithNewView(controller, view) {
  const data = controller[kController];
  const first = data.pendingPullIntos.peek();
  const { byteLength } = view;
  if (data.stream[kStream].state === 'closed') {
    if (byteLength !== 0) {
      throw invalidState('The view must be empty when the stream is closed');
    }
  } else if (byteLength === 0) {
    throw invalidState('The view must not be empty');
  }
  if (first.byteOffset + first.bytesFilled !== view.byteOffset) {
    throw new RangeErrorCtor('The view does not start where the request does');
  }
  if (first.bufferByteLength !== view.buffer.byteLength) {
    throw new RangeErrorCtor('The view\'s buffer has another length');
  }
  if (first.bytesFilled + byteLength > first.byteLength) {
    throw new RangeErrorCtor('The view is longer than the request');
  }
  first.buffer = transferBuffer(view.buffer);
  byteControllerRespondInternal(controller, byteLength);
}

// ------------------------------------------------------------------------
// tee

function cancelBoth(stream, tee) {
  tee.cancelPromise.resolve(
    readableStreamCancel(stream, [tee.reason1, tee.reason2]));
}

function teeCancelAlgorithms(stream, tee) {
  return [
    (reason) => {
      tee.canceled1 = true;
      tee.reason1 = reason;
      if (tee.canceled2) cancelBoth(stream, tee);
      return tee.cancelPromise.promise;
    },
    (reason) => {
      tee.canceled2 = true;
      tee.reason2 = reason;
      if (tee.canceled1) cancelBoth(stream, tee);
      return tee.cancelPromise.promise;
    },
  ];
}

function newTee() {
  return {
    reading: false,
    readAgain1: false,
    readAgain2: false,
    canceled1: false,
    canceled2: false,
    reason1: undefined,
    reason2: undefined,
    cancelPromise: withResolvers(),
  };
}

// "Queue a microtask", with the intrinsic.
function microtask(callback) {
  promiseThen(resolvedWith(undefined), callback);
}

function readableStreamDefaultTee(stream, cloneForBranch2 = false) {
  const reader = new ReadableStreamDefaultReader(stream);
  const tee = newTee();
  let branch1;
  let branch2;

  const pull = () => {
    if (tee.reading) {
      tee.readAgain1 = true;
      return resolvedWith(undefined);
    }
    tee.reading = true;
    defaultReaderRead(reader, {
      chunkSteps: (chunk) => {
        microtask(() => {
          tee.readAgain1 = false;
          let chunk2 = chunk;
          if (cloneForBranch2 && !tee.canceled2) {
            const { structuredClone } = require('internal/structured_clone');
            try {
              chunk2 = structuredClone(chunk);
            } catch (error) {
              defaultControllerError(branch1[kStream].controller, error);
              defaultControllerError(branch2[kStream].controller, error);
              tee.cancelPromise.resolve(readableStreamCancel(stream, error));
              return;
            }
          }
          if (!tee.canceled1) {
            defaultControllerEnqueue(branch1[kStream].controller, chunk);
          }
          if (!tee.canceled2) {
            defaultControllerEnqueue(branch2[kStream].controller, chunk2);
          }
          tee.reading = false;
          if (tee.readAgain1) pull();
        });
      },
      closeSteps: () => {
        tee.reading = false;
        if (!tee.canceled1) {
          defaultControllerClose(branch1[kStream].controller);
        }
        if (!tee.canceled2) {
          defaultControllerClose(branch2[kStream].controller);
        }
        if (!tee.canceled1 || !tee.canceled2) {
          tee.cancelPromise.resolve(undefined);
        }
      },
      errorSteps: () => {
        tee.reading = false;
      },
    });
    return resolvedWith(undefined);
  };
  const [cancel1, cancel2] = teeCancelAlgorithms(stream, tee);
  branch1 = createReadableStream(noop, pull, cancel1);
  branch2 = createReadableStream(noop, pull, cancel2);
  upon(reader[kReader].closed.promise, undefined, (reason) => {
    defaultControllerError(branch1[kStream].controller, reason);
    defaultControllerError(branch2[kStream].controller, reason);
    if (!tee.canceled1 || !tee.canceled2) tee.cancelPromise.resolve(undefined);
  });
  return [branch1, branch2];
}

function cloneAsUint8Array(view) {
  const buffer = sliceBuffer(
    view.buffer, view.byteOffset, view.byteOffset + view.byteLength);
  return new Uint8ArrayCtor(buffer);
}

function readableByteStreamTee(stream) {
  let reader = new ReadableStreamDefaultReader(stream);
  const tee = newTee();
  const branches = [];
  const controller = (index) => branches[index][kStream].controller;
  const canceled = (index) => (index === 0 ? tee.canceled1 : tee.canceled2);

  const forwardReaderError = (thisReader) => {
    upon(thisReader[kReader].closed.promise, undefined, (reason) => {
      if (thisReader !== reader) return;
      byteControllerError(controller(0), reason);
      byteControllerError(controller(1), reason);
      if (!tee.canceled1 || !tee.canceled2) tee.cancelPromise.resolve(undefined);
    });
  };

  // Both branches take a chunk; a clone that fails errors both.
  const cloneOrFail = (chunk) => {
    try {
      return cloneAsUint8Array(chunk);
    } catch (error) {
      byteControllerError(controller(0), error);
      byteControllerError(controller(1), error);
      tee.cancelPromise.resolve(readableStreamCancel(stream, error));
      return undefined;
    }
  };

  const again = () => {
    tee.reading = false;
    if (tee.readAgain1) pull(0);
    else if (tee.readAgain2) pull(1);
  };

  const pullWithDefaultReader = () => {
    if (isByobReader(reader)) {
      releaseReader(reader);
      reader = new ReadableStreamDefaultReader(stream);
      forwardReaderError(reader);
    }
    defaultReaderRead(reader, {
      chunkSteps: (chunk) => {
        microtask(() => {
          tee.readAgain1 = false;
          tee.readAgain2 = false;
          let chunk2 = chunk;
          if (!tee.canceled1 && !tee.canceled2) {
            chunk2 = cloneOrFail(chunk);
            if (chunk2 === undefined) return;
          }
          if (!tee.canceled1) byteControllerEnqueue(controller(0), chunk);
          if (!tee.canceled2) byteControllerEnqueue(controller(1), chunk2);
          again();
        });
      },
      closeSteps: () => {
        tee.reading = false;
        if (!tee.canceled1) byteControllerClose(controller(0));
        if (!tee.canceled2) byteControllerClose(controller(1));
        for (let i = 0; i < 2; i++) {
          if (controller(i)[kController].pendingPullIntos.length > 0) {
            byteControllerRespond(controller(i), 0);
          }
        }
        if (!tee.canceled1 || !tee.canceled2) {
          tee.cancelPromise.resolve(undefined);
        }
      },
      errorSteps: () => {
        tee.reading = false;
      },
    });
  };

  const pullWithByobReader = (view, forIndex) => {
    if (!isByobReader(reader)) {
      releaseReader(reader);
      reader = new ReadableStreamBYOBReader(stream);
      forwardReaderError(reader);
    }
    const otherIndex = 1 - forIndex;
    byobReaderRead(reader, view, 1, {
      chunkSteps: (chunk) => {
        microtask(() => {
          tee.readAgain1 = false;
          tee.readAgain2 = false;
          const byobCanceled = canceled(forIndex);
          if (!canceled(otherIndex)) {
            const cloned = cloneOrFail(chunk);
            if (cloned === undefined) return;
            if (!byobCanceled) {
              byteControllerRespondWithNewView(controller(forIndex), chunk);
            }
            byteControllerEnqueue(controller(otherIndex), cloned);
          } else if (!byobCanceled) {
            byteControllerRespondWithNewView(controller(forIndex), chunk);
          }
          again();
        });
      },
      closeSteps: (chunk) => {
        tee.reading = false;
        const byobCanceled = canceled(forIndex);
        const otherCanceled = canceled(otherIndex);
        if (!byobCanceled) byteControllerClose(controller(forIndex));
        if (!otherCanceled) byteControllerClose(controller(otherIndex));
        if (chunk !== undefined) {
          if (!byobCanceled) {
            byteControllerRespondWithNewView(controller(forIndex), chunk);
          }
          if (!otherCanceled &&
              controller(otherIndex)[kController].pendingPullIntos.length > 0) {
            byteControllerRespond(controller(otherIndex), 0);
          }
        }
        if (!byobCanceled || !otherCanceled) {
          tee.cancelPromise.resolve(undefined);
        }
      },
      errorSteps: () => {
        tee.reading = false;
      },
    });
  };

  const pull = (index) => {
    if (tee.reading) {
      if (index === 0) tee.readAgain1 = true;
      else tee.readAgain2 = true;
      return resolvedWith(undefined);
    }
    tee.reading = true;
    const request = byteControllerGetByobRequest(controller(index));
    if (request === null) pullWithDefaultReader();
    else pullWithByobReader(request[kByobRequest].view, index);
    return resolvedWith(undefined);
  };

  const [cancel1, cancel2] = teeCancelAlgorithms(stream, tee);
  branches[0] = createReadableByteStream(noop, () => pull(0), cancel1);
  branches[1] = createReadableByteStream(noop, () => pull(1), cancel2);
  forwardReaderError(reader);
  return branches;
}

// ------------------------------------------------------------------------
// The async iterator

function createAsyncIterator(stream, preventCancel) {
  const iterator = ObjectCreate(ReadableStreamAsyncIteratorPrototype);
  setIteratorState(iterators, iterator, {
    reader: new ReadableStreamDefaultReader(stream),
    preventCancel,
    ongoing: null,
    finished: false,
  });
  return iterator;
}

// Run `steps` after whatever next() or return() is still going on.
function chain(data, steps) {
  data.ongoing = data.ongoing === null
    ? steps() : promiseThen(data.ongoing, steps, steps);
  return data.ongoing;
}

function iteratorNext(data) {
  if (data.finished) return resolvedWith({ value: undefined, done: true });
  const { reader } = data;
  const { promise, resolve, reject } = withResolvers();
  defaultReaderRead(reader, {
    chunkSteps: (value) => {
      data.ongoing = null;
      resolve({ value, done: false });
    },
    closeSteps: () => {
      data.ongoing = null;
      data.finished = true;
      releaseReader(reader);
      resolve({ value: undefined, done: true });
    },
    errorSteps: (error) => {
      data.ongoing = null;
      data.finished = true;
      releaseReader(reader);
      reject(error);
    },
  });
  // One job later, as WebIDL's iterator does: a pull that the chunk set off
  // has started when the program sees the result.
  return promiseThen(promise, (result) => result);
}

function iteratorReturn(data, value) {
  if (data.finished) return resolvedWith({ value, done: true });
  data.finished = true;
  const { reader } = data;
  let result;
  if (!data.preventCancel) {
    result = readerGenericCancel(reader, value);
    releaseReader(reader);
  } else {
    releaseReader(reader);
    result = resolvedWith(undefined);
  }
  return promiseThen(result, () => ({ value, done: true }));
}

const { next, return: iteratorReturnMethod } = {
  next() {
    const data = iteratorState(iterators, this);
    if (data === undefined) {
      return promiseReject(invalidThis('ReadableStreamAsyncIterator'));
    }
    return chain(data, () => iteratorNext(data));
  },
  return(value) {
    const data = iteratorState(iterators, this);
    if (data === undefined) {
      return promiseReject(invalidThis('ReadableStreamAsyncIterator'));
    }
    return chain(data, () => iteratorReturn(data, value));
  },
};

const ReadableStreamAsyncIteratorPrototype = ObjectCreate(AsyncIteratorPrototype, {
  next: { configurable: true, enumerable: true, writable: true, value: next },
  return: {
    configurable: true, enumerable: true, writable: true,
    value: iteratorReturnMethod,
  },
  [Symbol.toStringTag]: {
    configurable: true, value: 'ReadableStream AsyncIterator',
  },
});

// ------------------------------------------------------------------------
// ReadableStream.from

function isObject(value) {
  return value !== null && (typeof value === 'object' || typeof value === 'function');
}

// GetIterator(value, async), with a sync iterable wrapped as the language
// wraps one for `for await`.
function asyncIteratorOf(iterable) {
  const method = iterable?.[SymbolAsyncIterator];
  if (method !== undefined && method !== null) {
    if (typeof method !== 'function') {
      throw new codes.ERR_ARG_NOT_ITERABLE(inspect(iterable));
    }
    const iterator = ReflectApply(method, iterable, []);
    if (!isObject(iterator)) {
      throw new TypeErrorCtor('The iterator is not an object');
    }
    return { iterator, next: iterator.next };
  }
  const syncMethod = iterable?.[SymbolIterator];
  if (typeof syncMethod !== 'function') {
    throw new codes.ERR_ARG_NOT_ITERABLE(inspect(iterable));
  }
  const iterator = ReflectApply(syncMethod, iterable, []);
  if (!isObject(iterator)) {
    throw new TypeErrorCtor('The iterator is not an object');
  }
  const wrapper = fromSyncIterator(iterator);
  return { iterator: wrapper, next: wrapper.next };
}

function fromSyncIterator(iterator) {
  const nextMethod = iterator.next;
  const unwrap = async (result, closeOnRejection) => {
    if (!isObject(result)) {
      throw new TypeErrorCtor('The iterator result is not an object');
    }
    const done = !!result.done;
    const raw = result.value;
    let value;
    try {
      value = await raw;
    } catch (error) {
      if (!done && closeOnRejection) {
        try {
          const close = iterator.return;
          if (close !== undefined && close !== null) {
            ReflectApply(close, iterator, []);
          }
        } catch {
          // The rejection is what the caller sees.
        }
      }
      throw error;
    }
    return { value, done };
  };
  return {
    next() {
      try {
        return unwrap(ReflectApply(nextMethod, iterator, []), true);
      } catch (error) {
        return promiseReject(error);
      }
    },
    get return() {
      const method = iterator.return;
      if (method === undefined || method === null) return undefined;
      return (value) => {
        try {
          return unwrap(ReflectApply(method, iterator, [value]), false);
        } catch (error) {
          return promiseReject(error);
        }
      };
    },
  };
}

function readableStreamFrom(iterable) {
  const record = asyncIteratorOf(iterable);
  let stream;
  const pull = () => {
    let result;
    try {
      result = resolvedWith(ReflectApply(record.next, record.iterator, []));
    } catch (error) {
      return promiseReject(error);
    }
    return promiseThen(result, (step) => {
      if (!isObject(step)) {
        throw new TypeErrorCtor('The iterator result is not an object');
      }
      const controller = stream[kStream].controller;
      if (step.done) defaultControllerClose(controller);
      else defaultControllerEnqueue(controller, step.value);
    });
  };
  const cancel = (reason) => {
    const { iterator } = record;
    let result;
    try {
      const method = iterator.return;
      if (method === undefined || method === null) return resolvedWith(undefined);
      result = resolvedWith(ReflectApply(method, iterator, [reason]));
    } catch (error) {
      return promiseReject(error);
    }
    return promiseThen(result, (step) => {
      if (!isObject(step)) {
        throw new TypeErrorCtor('The iterator result is not an object');
      }
    });
  };
  stream = createReadableStream(noop, pull, cancel, 0);
  return stream;
}

module.exports = {
  ReadableByteStreamController,
  ReadableStream,
  ReadableStreamBYOBReader,
  ReadableStreamBYOBRequest,
  ReadableStreamDefaultController,
  ReadableStreamDefaultReader,
  // Node's `stream/web` exports its tee operation.
  ReadableStreamTee(stream, cloneForBranch2 = false) {
    if (!isReadableStream(stream)) {
      throw new codes.ERR_INVALID_ARG_TYPE('stream', 'ReadableStream', stream);
    }
    if (typeof cloneForBranch2 !== 'boolean') {
      throw new codes.ERR_INVALID_ARG_TYPE(
        'cloneForBranch2', 'boolean', cloneForBranch2);
    }
    return readableStreamDefaultTee(stream, cloneForBranch2);
  },
  // For the writable side, piping, transforms and the bridges.
  createReadableStream,
  createReadableByteStream,
  defaultControllerCanCloseOrEnqueue,
  defaultControllerClose,
  defaultControllerDesiredSize,
  defaultControllerEnqueue,
  defaultControllerError,
  defaultControllerShouldCallPull,
  defaultReaderRead,
  isReadableStream,
  isReadableStreamLocked,
  readableStreamCancel,
  releaseReader,
  kStream,
  kReader,
};
