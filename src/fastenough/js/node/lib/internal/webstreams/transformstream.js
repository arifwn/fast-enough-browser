// TransformStream and its controller (`internal/webstreams/
// transformstream`), written from the Streams Standard.
'use strict';

const { inspect } = require('internal/util/inspect');
const readable = require('internal/webstreams/readablestream');
const writable = require('internal/webstreams/writablestream');
const {
  codes,
  TypeErrorCtor,
  customInspect,
  defineInterface,
  highWaterMarkOf,
  illegalConstructor,
  inspectAs,
  invalidState,
  invalidThis,
  kConstruct,
  optionalFunction,
  promiseCall,
  promiseReject,
  promiseThen,
  readStrategy,
  resolvedWith,
  sizeAlgorithmOf,
  toSource,
  upon,
  withResolvers,
} = require('internal/webstreams/util');

const {
  createReadableStream,
  defaultControllerCanCloseOrEnqueue,
  defaultControllerClose,
  defaultControllerDesiredSize,
  defaultControllerEnqueue,
  defaultControllerError,
  defaultControllerShouldCallPull,
} = readable;
const kReadable = readable.kStream;
const kWritable = writable.kStream;
const { createWritableStream, controllerErrorIfNeeded } = writable;
const { apply: ReflectApply } = Reflect;

const kTransform = Symbol('kTransform');
const kController = Symbol('kController');

function isTransformStream(value) {
  return value !== null && typeof value === 'object' && kTransform in value;
}

class TransformStream {
  constructor(transformer = {}, writableStrategy = {}, readableStrategy = {}) {
    const dictionary = toSource(transformer, 'transformer');
    const readableType = dictionary.readableType;
    const writableType = dictionary.writableType;
    const start = optionalFunction(dictionary.start, 'transformer.start');
    const readableRaw = readStrategy(readableStrategy);
    const writableRaw = readStrategy(writableStrategy);
    if (readableType !== undefined) {
      throw new codes.ERR_INVALID_ARG_VALUE.RangeError(
        'transformer.readableType', inspect(readableType));
    }
    if (writableType !== undefined) {
      throw new codes.ERR_INVALID_ARG_VALUE.RangeError(
        'transformer.writableType', inspect(writableType));
    }
    const readableHighWaterMark = highWaterMarkOf(readableRaw, 0);
    const readableSize = sizeAlgorithmOf(readableRaw);
    const writableHighWaterMark = highWaterMarkOf(writableRaw, 1);
    const writableSize = sizeAlgorithmOf(writableRaw);
    const started = withResolvers();
    initializeTransformStream(
      this, started.promise, writableHighWaterMark, writableSize,
      readableHighWaterMark, readableSize);
    const controller = new TransformStreamDefaultController(kConstruct);
    const transform = optionalFunction(
      dictionary.transform, 'transformer.transform');
    const flush = optionalFunction(dictionary.flush, 'transformer.flush');
    const cancel = optionalFunction(dictionary.cancel, 'transformer.cancel');
    setUpController(
      this, controller,
      transform === undefined
        ? (chunk) => identity(controller, chunk)
        : (chunk) => promiseCall(transform, dictionary, [chunk, controller]),
      flush === undefined
        ? () => resolvedWith(undefined)
        : () => promiseCall(flush, dictionary, [controller]),
      cancel === undefined
        ? () => resolvedWith(undefined)
        : (reason) => promiseCall(cancel, dictionary, [reason]));
    if (start === undefined) started.resolve(undefined);
    else started.resolve(ReflectApply(start, dictionary, [controller]));
  }

  get readable() {
    if (!isTransformStream(this)) throw invalidThis('TransformStream');
    return this[kTransform].readable;
  }

  get writable() {
    if (!isTransformStream(this)) throw invalidThis('TransformStream');
    return this[kTransform].writable;
  }

  [customInspect](depth, options) {
    if (!isTransformStream(this)) throw invalidThis('TransformStream');
    const data = this[kTransform];
    return inspectAs(this, {
      readable: data.readable,
      writable: data.writable,
      backpressure: data.backpressure,
    }, depth, options);
  }
}
defineInterface(TransformStream, 'TransformStream', ['readable', 'writable']);

function initializeTransformStream(
  stream, startPromise, writableHighWaterMark, writableSize,
  readableHighWaterMark, readableSize) {
  const data = {
    readable: undefined,
    writable: undefined,
    controller: undefined,
    backpressure: undefined,
    backpressureChange: undefined,
  };
  stream[kTransform] = data;
  const start = () => startPromise;
  data.writable = createWritableStream(
    start,
    (chunk) => sinkWrite(stream, chunk),
    () => sinkClose(stream),
    (reason) => sinkAbort(stream, reason),
    writableHighWaterMark, writableSize);
  data.readable = createReadableStream(
    start,
    () => sourcePull(stream),
    (reason) => sourceCancel(stream, reason),
    readableHighWaterMark, readableSize);
  setBackpressure(stream, true);
}

function readableController(data) {
  return data.readable[kReadable].controller;
}

function writableController(data) {
  return data.writable[kWritable].controller;
}

function errorStream(stream, error) {
  defaultControllerError(readableController(stream[kTransform]), error);
  errorWritableAndUnblockWrite(stream, error);
}

function errorWritableAndUnblockWrite(stream, error) {
  const data = stream[kTransform];
  clearAlgorithms(data.controller);
  controllerErrorIfNeeded(writableController(data), error);
  unblockWrite(stream);
}

function unblockWrite(stream) {
  if (stream[kTransform].backpressure) setBackpressure(stream, false);
}

function setBackpressure(stream, backpressure) {
  const data = stream[kTransform];
  data.backpressureChange?.resolve(undefined);
  data.backpressureChange = withResolvers();
  data.backpressure = backpressure;
}

// ------------------------------------------------------------------------
// The controller

function checkController(value) {
  if (value === null || typeof value !== 'object' || !(kController in value)) {
    throw invalidThis('TransformStreamDefaultController');
  }
}

class TransformStreamDefaultController {
  constructor(token = undefined) {
    if (token !== kConstruct) throw illegalConstructor();
    this[kController] = {
      __proto__: null, stream: undefined, finish: undefined,
    };
  }

  get desiredSize() {
    checkController(this);
    return defaultControllerDesiredSize(
      readableController(this[kController].stream[kTransform]));
  }

  enqueue(chunk = undefined) {
    checkController(this);
    enqueue(this, chunk);
  }

  error(reason = undefined) {
    checkController(this);
    errorStream(this[kController].stream, reason);
  }

  terminate() {
    checkController(this);
    terminate(this);
  }

  [customInspect](depth, options) {
    checkController(this);
    return inspectAs(
      this, { stream: this[kController].stream }, depth, options);
  }
}
defineInterface(TransformStreamDefaultController,
                'TransformStreamDefaultController',
                ['desiredSize', 'enqueue', 'error', 'terminate']);

function setUpController(stream, controller, transform, flush, cancel) {
  const data = controller[kController];
  data.stream = stream;
  data.transformAlgorithm = transform;
  data.flushAlgorithm = flush;
  data.cancelAlgorithm = cancel;
  stream[kTransform].controller = controller;
}

function identity(controller, chunk) {
  try {
    enqueue(controller, chunk);
  } catch (error) {
    return promiseReject(error);
  }
  return resolvedWith(undefined);
}

function clearAlgorithms(controller) {
  const data = controller[kController];
  data.transformAlgorithm = undefined;
  data.flushAlgorithm = undefined;
  data.cancelAlgorithm = undefined;
}

function enqueue(controller, chunk) {
  const { stream } = controller[kController];
  const data = stream[kTransform];
  const sink = readableController(data);
  if (!defaultControllerCanCloseOrEnqueue(sink)) {
    throw invalidState('Unable to enqueue');
  }
  try {
    defaultControllerEnqueue(sink, chunk);
  } catch (error) {
    errorWritableAndUnblockWrite(stream, error);
    throw data.readable[kReadable].storedError;
  }
  const backpressure = !defaultControllerShouldCallPull(sink);
  if (backpressure !== data.backpressure) setBackpressure(stream, true);
}

function performTransform(controller, chunk) {
  const result = controller[kController].transformAlgorithm(chunk);
  return promiseThen(result, undefined, (reason) => {
    errorStream(controller[kController].stream, reason);
    throw reason;
  });
}

function terminate(controller) {
  const { stream } = controller[kController];
  defaultControllerClose(readableController(stream[kTransform]));
  errorWritableAndUnblockWrite(
    stream, invalidState('TransformStream has been terminated'));
}

// ------------------------------------------------------------------------
// What the two sides do

function sinkWrite(stream, chunk) {
  const data = stream[kTransform];
  const { controller } = data;
  if (!data.backpressure) return performTransform(controller, chunk);
  return promiseThen(data.backpressureChange.promise, () => {
    const state = data.writable[kWritable];
    if (state.state === 'erroring') throw state.storedError;
    return performTransform(controller, chunk);
  });
}

// cancel() of the readable side, abort() of the writable side and close()
// end the stream once: the first of them makes the promise the others get.
function finishOnce(controller, algorithm, onDone, onFailed) {
  const data = controller[kController];
  const finish = withResolvers();
  data.finish = finish.promise;
  const result = algorithm();
  clearAlgorithms(controller);
  upon(result, () => onDone(finish), (reason) => onFailed(finish, reason));
  return finish.promise;
}

function sinkAbort(stream, reason) {
  const data = stream[kTransform];
  const { controller, readable: source } = data;
  if (controller[kController].finish !== undefined) {
    return controller[kController].finish;
  }
  const { cancelAlgorithm } = controller[kController];
  return finishOnce(controller, () => cancelAlgorithm(reason), (finish) => {
    const state = source[kReadable];
    if (state.state === 'errored') {
      finish.reject(state.storedError);
    } else {
      defaultControllerError(readableController(data), reason);
      finish.resolve(undefined);
    }
  }, (finish, error) => {
    defaultControllerError(readableController(data), error);
    finish.reject(error);
  });
}

function sinkClose(stream) {
  const data = stream[kTransform];
  const { controller, readable: source } = data;
  if (controller[kController].finish !== undefined) {
    return controller[kController].finish;
  }
  const { flushAlgorithm } = controller[kController];
  return finishOnce(controller, flushAlgorithm, (finish) => {
    const state = source[kReadable];
    if (state.state === 'errored') {
      finish.reject(state.storedError);
    } else {
      defaultControllerClose(readableController(data));
      finish.resolve(undefined);
    }
  }, (finish, error) => {
    defaultControllerError(readableController(data), error);
    finish.reject(error);
  });
}

function sourceCancel(stream, reason) {
  const data = stream[kTransform];
  const { controller, writable: sink } = data;
  if (controller[kController].finish !== undefined) {
    return controller[kController].finish;
  }
  const { cancelAlgorithm } = controller[kController];
  return finishOnce(controller, () => cancelAlgorithm(reason), (finish) => {
    const state = sink[kWritable];
    if (state.state === 'errored') {
      finish.reject(state.storedError);
    } else {
      controllerErrorIfNeeded(writableController(data), reason);
      unblockWrite(stream);
      finish.resolve(undefined);
    }
  }, (finish, error) => {
    controllerErrorIfNeeded(writableController(data), error);
    unblockWrite(stream);
    finish.reject(error);
  });
}

function sourcePull(stream) {
  setBackpressure(stream, false);
  return stream[kTransform].backpressureChange.promise;
}

module.exports = {
  TransformStream,
  TransformStreamDefaultController,
  isTransformStream,
};
