// util.types (`internal/util/types`): what can be told from the realm's own
// methods. isProxy is always false: a proxy cannot be told from its target.
'use strict';

const { getOwnPropertyDescriptor, getPrototypeOf } = Object;
const { apply } = Reflect;
const toTag = Object.prototype.toString;
const TypedArrayPrototype = getPrototypeOf(Uint8Array.prototype);
const getter = (prototype, name) =>
  getOwnPropertyDescriptor(prototype, name).get;
const typedArrayName = getter(TypedArrayPrototype, Symbol.toStringTag);
const binding = internalBinding('util');
const { promiseDetails } = binding;
const sharedLength = typeof SharedArrayBuffer === 'function'
  ? getter(SharedArrayBuffer.prototype, 'byteLength') : null;

function probe(method, value, ...args) {
  if (value === null || typeof value !== 'object') return false;
  try {
    apply(method, value, args);
    return true;
  } catch {
    return false;
  }
}

const typed = (name) => (value) => apply(typedArrayName, value, []) === name;
const tagged = (tag) => (value) => apply(toTag, value, []) === tag;

const mapSize = getter(Map.prototype, 'size');
const setSize = getter(Set.prototype, 'size');
const bufferLength = getter(ArrayBuffer.prototype, 'byteLength');
const viewLength = getter(DataView.prototype, 'byteLength');
const regExpSource = getter(RegExp.prototype, 'source');
const { getTime } = Date.prototype;
const boxes = {
  Number: Number.prototype.valueOf,
  String: String.prototype.valueOf,
  Boolean: Boolean.prototype.valueOf,
  Symbol: Symbol.prototype.valueOf,
  BigInt: BigInt.prototype.valueOf,
};
const weakSetHas = WeakSet.prototype.has;
const weakMapHas = WeakMap.prototype.has;

const isArrayBuffer = (value) => probe(bufferLength, value);
const isSharedArrayBuffer = (value) =>
  sharedLength !== null && probe(sharedLength, value);
const isDataView = (value) => probe(viewLength, value);
const isTypedArray = (value) =>
  apply(typedArrayName, value, []) !== undefined;

const types = {
  isAnyArrayBuffer: (value) =>
    isArrayBuffer(value) || isSharedArrayBuffer(value),
  isArgumentsObject: tagged('[object Arguments]'),
  isArrayBuffer,
  isArrayBufferView: (value) => ArrayBuffer.isView(value),
  isAsyncFunction: (value) => typeof value === 'function' &&
    (apply(toTag, value, []) === '[object AsyncFunction]' ||
     apply(toTag, value, []) === '[object AsyncGeneratorFunction]'),
  isBigIntObject: (value) => probe(boxes.BigInt, value),
  isBooleanObject: (value) => probe(boxes.Boolean, value),
  isBoxedPrimitive: (value) => types.isNumberObject(value) ||
    types.isStringObject(value) || types.isBooleanObject(value) ||
    types.isBigIntObject(value) || types.isSymbolObject(value),
  isDataView,
  isDate: (value) => probe(getTime, value),
  isExternal: () => false,
  isGeneratorFunction: (value) => typeof value === 'function' &&
    (apply(toTag, value, []) === '[object GeneratorFunction]' ||
     apply(toTag, value, []) === '[object AsyncGeneratorFunction]'),
  isGeneratorObject: (value) => value !== null && typeof value === 'object' &&
    (apply(toTag, value, []) === '[object Generator]' ||
     apply(toTag, value, []) === '[object AsyncGenerator]'),
  isMap: (value) => probe(mapSize, value),
  isMapIterator: tagged('[object Map Iterator]'),
  isModuleNamespaceObject: (value) => value !== null &&
    typeof value === 'object' && getPrototypeOf(value) === null &&
    apply(toTag, value, []) === '[object Module]',
  isNativeError: (value) => value !== null && typeof value === 'object' &&
    apply(toTag, value, []) === '[object Error]',
  isNumberObject: (value) => probe(boxes.Number, value),
  isPromise: (value) => promiseDetails(value) !== undefined,
  isProxy: () => false,
  isRegExp: (value) => value !== RegExp.prototype &&
    probe(regExpSource, value),
  isSet: (value) => probe(setSize, value),
  isSetIterator: tagged('[object Set Iterator]'),
  isSharedArrayBuffer,
  isStringObject: (value) => probe(boxes.String, value),
  isSymbolObject: (value) => probe(boxes.Symbol, value),
  isTypedArray,
  isUint8Array: typed('Uint8Array'),
  isUint8ClampedArray: typed('Uint8ClampedArray'),
  isUint16Array: typed('Uint16Array'),
  isUint32Array: typed('Uint32Array'),
  isInt8Array: typed('Int8Array'),
  isInt16Array: typed('Int16Array'),
  isInt32Array: typed('Int32Array'),
  isFloat16Array: typed('Float16Array'),
  isFloat32Array: typed('Float32Array'),
  isFloat64Array: typed('Float64Array'),
  isBigInt64Array: typed('BigInt64Array'),
  isBigUint64Array: typed('BigUint64Array'),
  isWeakMap: (value) => probe(weakMapHas, value, {}),
  isWeakSet: (value) => probe(weakSetHas, value, {}),
};

module.exports = types;
