// What the Web Streams files share (`internal/webstreams/util`): promise
// helpers, the queue, WebIDL argument conversion, errors and inspect.
'use strict';

const errors = require('internal/errors');
const { inspect } = require('internal/util/inspect');

const PromiseCtor = Promise;
const RangeErrorCtor = RangeError;
const TypeErrorCtor = TypeError;
const NumberCtor = Number;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const promiseThen = uncurry(Promise.prototype.then);
const promiseReject = Promise.reject.bind(Promise);
const withResolvers = Promise.withResolvers.bind(Promise);
const { apply: ReflectApply } = Reflect;
const {
  create: ObjectCreate,
  defineProperty: ObjectDefineProperty,
  getPrototypeOf: ObjectGetPrototypeOf,
} = Object;
const MathTrunc = Math.trunc;
const MathMax = Math.max;
const isFiniteNumber = Number.isFinite;
const customInspect = Symbol.for('nodejs.util.inspect.custom');
const toStringTag = Symbol.toStringTag;

// The token the constructors that programs may not call are given.
const kConstruct = Symbol('kConstruct');

function noop() {}

// The codes these files throw. A program sees TypeError or RangeError as the
// `constructor` of Node's errors (WPT asks for that); internal/errors gives
// the subclass, so it is set here on each error.
function withBase(Class, Base) {
  return function (...args) {
    const error = new Class(...args);
    Object.defineProperty(error, 'constructor', {
      configurable: true, writable: true, enumerable: false, value: Base,
    });
    return error;
  };
}

const codes = {
  __proto__: null,
};
for (const name of [
  'ERR_ARG_NOT_ITERABLE', 'ERR_ILLEGAL_CONSTRUCTOR', 'ERR_INVALID_ARG_TYPE',
  'ERR_INVALID_ARG_VALUE', 'ERR_INVALID_STATE', 'ERR_INVALID_THIS',
  'ERR_MISSING_OPTION',
]) {
  codes[name] = withBase(errors.codes[name], TypeError);
}
codes.ERR_INVALID_ARG_VALUE.RangeError = withBase(
  errors.codes.ERR_INVALID_ARG_VALUE.RangeError, RangeError);
codes.ERR_OUT_OF_RANGE = withBase(errors.codes.ERR_OUT_OF_RANGE, RangeError);

// "A promise resolved with value": always a new promise, one job later for
// a thenable, as WebIDL does it (Promise.resolve would hand a promise back).
function resolvedWith(value) {
  return new PromiseCtor((resolve) => resolve(value));
}

function markHandled(promise) {
  promiseThen(promise, undefined, noop);
}

function rejectedHandled(reason) {
  const promise = promiseReject(reason);
  markHandled(promise);
  return promise;
}

// Call an underlying source's (sink's, transformer's) method and give a
// promise for what it returns or throws.
function promiseCall(fn, thisArg, args) {
  try {
    return resolvedWith(ReflectApply(fn, thisArg, args));
  } catch (error) {
    return promiseReject(error);
  }
}

// "Upon fulfillment / rejection": react without making the reaction's own
// promise a rejection anybody has to handle.
function upon(promise, onFulfilled, onRejected) {
  markHandled(promiseThen(promise, onFulfilled, onRejected));
}

// A FIFO with O(1) shift: a stream may hold 100,000 chunks.
class Queue {
  constructor() {
    this.items = [];
    this.head = 0;
  }

  get length() {
    return this.items.length - this.head;
  }

  push(item) {
    this.items.push(item);
  }

  peek() {
    return this.items[this.head];
  }

  shift() {
    const { items } = this;
    const item = items[this.head];
    items[this.head] = undefined;
    this.head++;
    if (this.head === items.length) {
      items.length = 0;
      this.head = 0;
    } else if (this.head > 512 && this.head * 2 > items.length) {
      items.copyWithin(0, this.head);
      items.length -= this.head;
      this.head = 0;
    }
    return item;
  }
}

function invalidState(message) {
  return new codes.ERR_INVALID_STATE(message);
}

function invalidThis(type) {
  return new codes.ERR_INVALID_THIS(type);
}

function illegalConstructor() {
  return new codes.ERR_ILLEGAL_CONSTRUCTOR();
}

// An optional dictionary or object argument. `null` is the empty one.
function toDictionary(value, name) {
  if (value === undefined || value === null) return {};
  if (typeof value !== 'object' && typeof value !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', value);
  }
  return value;
}

// An underlying source, sink or transformer: absent, or an object.
function toSource(value, name) {
  if (value === undefined) return {};
  if (value === null || (typeof value !== 'object' && typeof value !== 'function')) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', value);
  }
  return value;
}

function optionalFunction(value, name) {
  if (value !== undefined && typeof value !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'function', value);
  }
  return value;
}

// [EnforceRange] unsigned long long.
function toUnsigned(value, name) {
  const number = NumberCtor(value);
  if (!isFiniteNumber(number)) {
    throw new codes.ERR_INVALID_ARG_VALUE(name, value);
  }
  const integer = MathTrunc(number) + 0;
  if (integer < 0 || integer > NumberCtor.MAX_SAFE_INTEGER) {
    throw new codes.ERR_INVALID_ARG_VALUE(name, value);
  }
  return integer;
}

// A queuing strategy's two members, read in Node's order.
function readStrategy(strategy) {
  const dictionary = toDictionary(strategy, 'strategy');
  const size = dictionary.size;
  const highWaterMark = dictionary.highWaterMark;
  return { size, highWaterMark };
}

function highWaterMarkOf(strategy, fallback) {
  const { highWaterMark } = strategy;
  if (highWaterMark === undefined) return fallback;
  const number = NumberCtor(highWaterMark);
  if (number !== number || number < 0) {
    throw new codes.ERR_INVALID_ARG_VALUE.RangeError(
      'strategy.highWaterMark', inspect(highWaterMark));
  }
  return number;
}

function sizeAlgorithmOf(strategy) {
  const size = optionalFunction(strategy.size, 'strategy.size');
  if (size === undefined) return sizeOne;
  return (chunk) => NumberCtor(size(chunk));
}

function sizeOne() {
  return 1;
}

// The queue of values with their sizes of the default controllers and the
// writable side ("enqueue value with size" and "reset queue").
function resetQueue(controller) {
  controller.queue = new Queue();
  controller.queueTotalSize = 0;
}

function enqueueValueWithSize(controller, value, size) {
  if (typeof size !== 'number' || size !== size || size < 0 || size === Infinity) {
    throw new codes.ERR_INVALID_ARG_VALUE.RangeError('size', inspect(size));
  }
  controller.queue.push({ value, size });
  controller.queueTotalSize += size;
}

function dequeueValue(controller) {
  const { value, size } = controller.queue.shift();
  controller.queueTotalSize -= size;
  if (controller.queueTotalSize < 0) controller.queueTotalSize = 0;
  return value;
}

// `Name { field: value }`, as Node's webstreams print.
function inspectAs(object, fields, depth, options) {
  if (depth < 0) return undefined;
  // Node hands a custom inspect the whole depth in `options` and Node's
  // webstreams take one off it. js.node's inspect has already taken the
  // nesting off, so one is left over at least.
  const next = {
    ...options,
    depth: options.depth === null ? null : MathMax(options.depth - 1, 1),
  };
  return `${object.constructor.name} ${inspect(fields, next)}`;
}

// The class string, enumerable members and `name`s that WebIDL gives an
// interface.
function defineInterface(Class, name, members) {
  const prototype = Class.prototype;
  if (name !== undefined) {
    ObjectDefineProperty(prototype, toStringTag, {
      configurable: true, value: name,
    });
  }
  for (const member of members) {
    ObjectDefineProperty(prototype, member, { enumerable: true });
  }
}

const AsyncIteratorPrototype = ObjectGetPrototypeOf(
  ObjectGetPrototypeOf((async function* () {}).prototype));

module.exports = {
  AsyncIteratorPrototype,
  ObjectCreate,
  ObjectDefineProperty,
  Queue,
  RangeErrorCtor,
  TypeErrorCtor,
  codes,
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
};
