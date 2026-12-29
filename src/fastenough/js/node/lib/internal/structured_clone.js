// HTML structuredClone (`internal/structured_clone`) with an explicit stack.
'use strict';

const binding = internalBinding('url');
const { codes } = require('internal/errors');
const { DOMException } = require('internal/web/dom_exception');
const { isURL, isURLSearchParams } = require('internal/url');
const types = require('internal/util/types');

const {
  defineProperty: ObjectDefineProperty,
  getOwnPropertyDescriptor: ObjectGetOwnPropertyDescriptor,
  getPrototypeOf: ObjectGetPrototypeOf,
  keys: ObjectKeys,
} = Object;
const { isArray: ArrayIsArray } = Array;
const { apply: ReflectApply } = Reflect;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const hasOwn = uncurry(Object.prototype.hasOwnProperty);
const arrayPush = uncurry(Array.prototype.push);
const mapEntries = uncurry(Map.prototype.entries);
const mapSet = uncurry(Map.prototype.set);
const setValues = uncurry(Set.prototype.values);
const setAdd = uncurry(Set.prototype.add);
const weakMapGet = uncurry(WeakMap.prototype.get);
const weakMapSet = uncurry(WeakMap.prototype.set);
const weakMapHas = uncurry(WeakMap.prototype.has);
const weakRefDeref = WeakRef.prototype.deref;
const finRegUnregister = FinalizationRegistry.prototype.unregister;

const BooleanCtor = Boolean;
const NumberCtor = Number;
const StringCtor = String;
const BigIntCtor = BigInt;
const DateCtor = Date;
const RegExpCtor = RegExp;
const MapCtor = Map;
const SetCtor = Set;
const WeakMapCtor = WeakMap;
const ArrayCtor = Array;
const ArrayPrototype = ArrayCtor.prototype;
const ObjectPrototype = Object.prototype;
const DataViewCtor = DataView;

const booleanValueOf = uncurry(BooleanCtor.prototype.valueOf);
const numberValueOf = uncurry(NumberCtor.prototype.valueOf);
const stringValueOf = uncurry(StringCtor.prototype.valueOf);
const bigIntValueOf = uncurry(BigIntCtor.prototype.valueOf);
const dateGetTime = uncurry(DateCtor.prototype.getTime);
const regExpSource = uncurry(ObjectGetOwnPropertyDescriptor(RegExpCtor.prototype, 'source').get);
const regExpFlags = uncurry(ObjectGetOwnPropertyDescriptor(RegExpCtor.prototype, 'flags').get);

const TypedArrayProto = ObjectGetPrototypeOf(Uint8Array.prototype);
const typedArrayTag = uncurry(ObjectGetOwnPropertyDescriptor(TypedArrayProto, Symbol.toStringTag).get);
const typedArrayBuffer = uncurry(ObjectGetOwnPropertyDescriptor(TypedArrayProto, 'buffer').get);
const typedArrayOffset = uncurry(ObjectGetOwnPropertyDescriptor(TypedArrayProto, 'byteOffset').get);
const typedArrayLength = uncurry(ObjectGetOwnPropertyDescriptor(TypedArrayProto, 'length').get);
const dataViewBuffer = uncurry(ObjectGetOwnPropertyDescriptor(DataViewCtor.prototype, 'buffer').get);
const dataViewOffset = uncurry(ObjectGetOwnPropertyDescriptor(DataViewCtor.prototype, 'byteOffset').get);
const dataViewByteLength = uncurry(ObjectGetOwnPropertyDescriptor(DataViewCtor.prototype, 'byteLength').get);

const TYPED_ARRAY_CTORS = {
  Int8Array,
  Uint8Array,
  Uint8ClampedArray,
  Int16Array,
  Uint16Array,
  Int32Array,
  Uint32Array,
  Float16Array,
  Float32Array,
  Float64Array,
  BigInt64Array,
  BigUint64Array,
};

const ERROR_CTORS = {
  Error,
  EvalError,
  RangeError,
  ReferenceError,
  SyntaxError,
  TypeError,
  URIError,
};

const SymbolIterator = Symbol.iterator;
const errorNameGet = uncurry(ObjectGetOwnPropertyDescriptor(DOMException.prototype, 'name').get);
const errorMessageGet = uncurry(ObjectGetOwnPropertyDescriptor(DOMException.prototype, 'message').get);

function isDOMException(value) {
  if (value === null || typeof value !== 'object') return false;
  try {
    errorNameGet(value);
    return true;
  } catch {
    return false;
  }
}

function isWeakRef(value) {
  if (value === null || typeof value !== 'object') return false;
  try {
    ReflectApply(weakRefDeref, value, []);
    return true;
  } catch {
    return false;
  }
}

function isFinalizationRegistry(value) {
  if (value === null || typeof value !== 'object') return false;
  try {
    ReflectApply(finRegUnregister, value, [{}]);
    return true;
  } catch {
    return false;
  }
}

function dataCloneError(message) {
  return new DOMException(message, 'DataCloneError');
}

function collectTransferList(options) {
  if (options === undefined) return [];
  if (options === null || typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options',
      'Options cannot be converted to a dictionary',
      options
    );
  }
  const rawTransfer = options.transfer;
  if (rawTransfer === undefined) return [];
  if (
    rawTransfer === null ||
    typeof rawTransfer !== 'object' ||
    typeof rawTransfer[SymbolIterator] !== 'function'
  ) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'options.transfer',
      'transfer in Options cannot be converted to sequence',
      rawTransfer
    );
  }
  const seen = new SetCtor();
  const list = [];
  for (const item of rawTransfer) {
    if (!types.isArrayBuffer(item)) {
      throw dataCloneError('Found invalid value in transferList.');
    }
    if (binding.isDetachedBuffer(item)) {
      throw dataCloneError('Cannot transfer object of unsupported type.');
    }
    if (seen.has(item)) {
      throw dataCloneError('Transfer list contains duplicate ArrayBuffer');
    }
    setAdd(seen, item);
    arrayPush(list, item);
  }
  return list;
}

function structuredClone(value, options = undefined) {
  if (arguments.length === 0) {
    throw new codes.ERR_MISSING_ARGS('value');
  }
  const transferList = collectTransferList(options);
  const memory = new WeakMapCtor();
  const stack = [];

  function cloneBuffer(buf) {
    if (weakMapHas(memory, buf)) {
      return weakMapGet(memory, buf);
    }
    if (binding.isDetachedBuffer(buf)) {
      throw dataCloneError('An ArrayBuffer is detached and could not be cloned.');
    }
    const copy = binding.cloneArrayBuffer(buf);
    weakMapSet(memory, buf, copy);
    return copy;
  }

  function allocate(val) {
    if (val === null || val === undefined) return val;
    const t = typeof val;
    if (t === 'boolean' || t === 'number' || t === 'bigint' || t === 'string') {
      return val;
    }
    if (t === 'symbol' || t === 'function') {
      throw dataCloneError(`${t === 'symbol' ? 'Symbol' : String(val)} could not be cloned.`);
    }

    if (weakMapHas(memory, val)) {
      return weakMapGet(memory, val);
    }

    const proto = ObjectGetPrototypeOf(val);
    if (proto === ObjectPrototype || proto === null) {
      const c = {};
      weakMapSet(memory, val, c);
      const keys = ObjectKeys(val);
      if (keys.length > 0) {
        arrayPush(stack, { kind: 'props', source: val, target: c, keys, idx: 0 });
      }
      return c;
    }
    if (proto === ArrayPrototype && ArrayIsArray(val)) {
      const c = new ArrayCtor(val.length);
      weakMapSet(memory, val, c);
      const keys = ObjectKeys(val);
      if (keys.length > 0) {
        arrayPush(stack, { kind: 'props', source: val, target: c, keys, idx: 0 });
      }
      return c;
    }

    if (
      isURL(val) ||
      isURLSearchParams(val) ||
      types.isWeakMap(val) ||
      types.isWeakSet(val) ||
      types.isPromise(val) ||
      isWeakRef(val) ||
      isFinalizationRegistry(val)
    ) {
      throw dataCloneError('Object could not be cloned.');
    }

    if (types.isBooleanObject(val)) {
      const c = new BooleanCtor(booleanValueOf(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isNumberObject(val)) {
      const c = new NumberCtor(numberValueOf(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isStringObject(val)) {
      const c = new StringCtor(stringValueOf(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isBigIntObject(val)) {
      const c = Object(bigIntValueOf(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isSymbolObject(val)) {
      throw dataCloneError('Symbol object could not be cloned.');
    }
    if (types.isDate(val)) {
      const c = new DateCtor(dateGetTime(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isRegExp(val)) {
      const c = new RegExpCtor(regExpSource(val), regExpFlags(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isArrayBuffer(val)) {
      return cloneBuffer(val);
    }
    if (types.isDataView(val)) {
      const buf = dataViewBuffer(val);
      if (binding.isDetachedBuffer(buf)) {
        throw dataCloneError('An ArrayBuffer is detached and could not be cloned.');
      }
      const clonedBuf = cloneBuffer(buf);
      const c = new DataViewCtor(clonedBuf, dataViewOffset(val), dataViewByteLength(val));
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isTypedArray(val)) {
      const tag = typedArrayTag(val);
      const Ctor = TYPED_ARRAY_CTORS[tag];
      const buf = typedArrayBuffer(val);
      if (binding.isDetachedBuffer(buf)) {
        throw dataCloneError('An ArrayBuffer is detached and could not be cloned.');
      }
      const clonedBuf = cloneBuffer(buf);
      const offset = typedArrayOffset(val);
      const len = typedArrayLength(val);
      const c = new Ctor(clonedBuf, offset, len);
      weakMapSet(memory, val, c);
      return c;
    }
    if (isDOMException(val)) {
      const c = new DOMException(errorMessageGet(val), errorNameGet(val));
      if (typeof val.stack === 'string') {
        ObjectDefineProperty(c, 'stack', {
          value: val.stack,
          enumerable: false,
          writable: true,
          configurable: true,
        });
      }
      weakMapSet(memory, val, c);
      return c;
    }
    if (types.isNativeError(val)) {
      const rawName = val.name;
      const Ctor = hasOwn(ERROR_CTORS, rawName) ? ERROR_CTORS[rawName] : Error;
      const c = hasOwn(val, 'message')
        ? new Ctor(`${val.message}`)
        : new Ctor();
      if (typeof val.stack === 'string') {
        ObjectDefineProperty(c, 'stack', {
          value: val.stack,
          enumerable: false,
          writable: true,
          configurable: true,
        });
      }
      weakMapSet(memory, val, c);
      if (hasOwn(val, 'cause')) {
        arrayPush(stack, { kind: 'cause', target: c, value: val.cause });
      }
      return c;
    }
    if (types.isMap(val)) {
      const c = new MapCtor();
      weakMapSet(memory, val, c);
      const entries = [];
      for (const pair of mapEntries(val)) {
        arrayPush(entries, pair);
      }
      if (entries.length > 0) {
        arrayPush(stack, { kind: 'map', target: c, entries, idx: 0 });
      }
      return c;
    }
    if (types.isSet(val)) {
      const c = new SetCtor();
      weakMapSet(memory, val, c);
      const values = [];
      for (const item of setValues(val)) {
        arrayPush(values, item);
      }
      if (values.length > 0) {
        arrayPush(stack, { kind: 'set', target: c, values, idx: 0 });
      }
      return c;
    }
    if (ArrayIsArray(val)) {
      const c = new ArrayCtor(val.length);
      weakMapSet(memory, val, c);
      const keys = ObjectKeys(val);
      if (keys.length > 0) {
        arrayPush(stack, { kind: 'props', source: val, target: c, keys, idx: 0 });
      }
      return c;
    }

    const c = {};
    weakMapSet(memory, val, c);
    const keys = ObjectKeys(val);
    if (keys.length > 0) {
      arrayPush(stack, { kind: 'props', source: val, target: c, keys, idx: 0 });
    }
    return c;
  }

  const root = allocate(value);

  while (stack.length > 0) {
    const frame = stack[stack.length - 1];
    if (frame.kind === 'cause') {
      stack.pop();
      const clonedCause = allocate(frame.value);
      ObjectDefineProperty(frame.target, 'cause', {
        value: clonedCause,
        enumerable: false,
        writable: true,
        configurable: true,
      });
    } else if (frame.kind === 'props') {
      const key = frame.keys[frame.idx++];
      if (frame.idx >= frame.keys.length) {
        stack.pop();
      }
      const clonedProp = allocate(frame.source[key]);
      ObjectDefineProperty(frame.target, key, {
        value: clonedProp,
        enumerable: true,
        writable: true,
        configurable: true,
      });
    } else if (frame.kind === 'map') {
      const pair = frame.entries[frame.idx++];
      if (frame.idx >= frame.entries.length) {
        stack.pop();
      }
      const ck = allocate(pair[0]);
      const cv = allocate(pair[1]);
      mapSet(frame.target, ck, cv);
    } else if (frame.kind === 'set') {
      const item = frame.values[frame.idx++];
      if (frame.idx >= frame.values.length) {
        stack.pop();
      }
      const cv = allocate(item);
      setAdd(frame.target, cv);
    }
  }

  for (let i = 0; i < transferList.length; i++) {
    binding.detachArrayBuffer(transferList[i]);
  }

  return root;
}

module.exports = { structuredClone };
