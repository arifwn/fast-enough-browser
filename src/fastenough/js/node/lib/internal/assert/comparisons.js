// Loose and strict deep equality (`internal/assert/comparisons`).
'use strict';

const types = require('internal/util/types');
const { isDeepStrictEqual } = require('internal/util/equal');

const {
  keys: ObjectKeys,
  getOwnPropertyDescriptor,
  getPrototypeOf: ObjectGetPrototypeOf,
  is: ObjectIs,
  prototype: ObjectPrototype,
} = Object;
const { isArray: ArrayIsArray } = Array;
const { isNaN: NumberIsNaN } = Number;
const { apply: ReflectApply } = Reflect;

const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const hasOwn = uncurry(ObjectPrototype.hasOwnProperty);
const mapHas = uncurry(Map.prototype.has);
const mapGet = uncurry(Map.prototype.get);
const mapSet = uncurry(Map.prototype.set);
const mapDelete = uncurry(Map.prototype.delete);
const mapSize = uncurry(getOwnPropertyDescriptor(Map.prototype, 'size').get);
const setSize = uncurry(getOwnPropertyDescriptor(Set.prototype, 'size').get);
const typedArrayTag = uncurry(
  getOwnPropertyDescriptor(
    ObjectGetPrototypeOf(Uint8Array.prototype),
    Symbol.toStringTag
  ).get
);
const arrayPush = uncurry(Array.prototype.push);
const arraySplice = uncurry(Array.prototype.splice);
const arrayFilter = uncurry(Array.prototype.filter);
const regExpTest = uncurry(RegExp.prototype.test);
const dateGetTime = uncurry(Date.prototype.getTime);

const boxedChecks = [
  [types.isNumberObject, uncurry(Number.prototype.valueOf)],
  [types.isStringObject, uncurry(String.prototype.valueOf)],
  [types.isBooleanObject, uncurry(Boolean.prototype.valueOf)],
  [types.isSymbolObject, uncurry(Symbol.prototype.valueOf)],
  [types.isBigIntObject, uncurry(BigInt.prototype.valueOf)],
];

function sameBytes(a, b) {
  const x = new Uint8Array(a.buffer ?? a, a.byteOffset ?? 0, a.byteLength);
  const y = new Uint8Array(b.buffer ?? b, b.byteOffset ?? 0, b.byteLength);
  if (x.length !== y.length) return false;
  for (let i = 0; i < x.length; i++) {
    if (x[i] !== y[i]) return false;
  }
  return true;
}

function sameMembers(a, b, matcher) {
  const remaining = [];
  for (const item of b) arrayPush(remaining, item);
  for (const item of a) {
    let index = -1;
    for (let i = 0; i < remaining.length; i++) {
      if (matcher(item, remaining[i])) {
        index = i;
        break;
      }
    }
    if (index === -1) return false;
    arraySplice(remaining, index, 1);
  }
  return true;
}

function isErrorObj(value) {
  return types.isNativeError(value) || value instanceof Error;
}

function looseEqual(a, b, memo) {
  if (a === b) return true;
  if (NumberIsNaN(a) && NumberIsNaN(b)) return true;
  if (typeof a === 'function' || typeof b === 'function') return false;
  if (
    (a === null || typeof a !== 'object') &&
    (b === null || typeof b !== 'object')
  ) {
    // eslint-disable-next-line eqeqeq
    return a == b;
  }
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') {
    return false;
  }

  const seen = mapGet(memo, a);
  if (seen !== undefined) return seen === b;

  if (ArrayIsArray(a) !== ArrayIsArray(b)) return false;
  if (ArrayIsArray(a) && a.length !== b.length) return false;

  const isDateA = types.isDate(a);
  if (isDateA !== types.isDate(b)) return false;
  if (isDateA && !ObjectIs(dateGetTime(a), dateGetTime(b))) return false;

  const isReA = types.isRegExp(a);
  if (isReA !== types.isRegExp(b)) return false;
  if (
    isReA &&
    (a.source !== b.source || a.flags !== b.flags || a.lastIndex !== b.lastIndex)
  ) {
    return false;
  }

  const isTaA = types.isTypedArray(a);
  if (isTaA !== types.isTypedArray(b)) return false;
  if (isTaA) {
    if (typedArrayTag(a) !== typedArrayTag(b) || !sameBytes(a, b)) return false;
  } else {
    const isDvA = types.isDataView(a);
    if (isDvA !== types.isDataView(b)) return false;
    if (isDvA) {
      if (!sameBytes(a, b)) return false;
    } else {
      const isAbA = types.isAnyArrayBuffer(a);
      if (isAbA !== types.isAnyArrayBuffer(b)) return false;
      if (isAbA && !sameBytes(a, b)) return false;
    }
  }

  for (let i = 0; i < boxedChecks.length; i++) {
    const [check, valueOf] = boxedChecks[i];
    const isA = check(a);
    if (isA !== check(b)) return false;
    if (isA && !ObjectIs(valueOf(a), valueOf(b))) return false;
  }

  const isErrA = isErrorObj(a);
  if (isErrA !== isErrorObj(b)) return false;
  if (isErrA) {
    if (
      a.constructor !== b.constructor ||
      a.message !== b.message ||
      a.name !== b.name
    ) {
      return false;
    }
  }

  if (types.isPromise(a) || types.isPromise(b)) return false;
  if (types.isWeakMap(a) || types.isWeakMap(b)) return false;
  if (types.isWeakSet(a) || types.isWeakSet(b)) return false;

  mapSet(memo, a, b);
  try {
    if (isErrA && !looseEqual(a.cause, b.cause, memo)) return false;
    const isSetA = types.isSet(a);
    if (isSetA !== types.isSet(b)) return false;
    if (isSetA) {
      if (
        setSize(a) !== setSize(b) ||
        !sameMembers(a, b, (x, y) => looseEqual(x, y, memo))
      ) {
        return false;
      }
    }
    const isMapA = types.isMap(a);
    if (isMapA !== types.isMap(b)) return false;
    if (isMapA) {
      if (
        mapSize(a) !== mapSize(b) ||
        !sameMembers(
          a,
          b,
          (x, y) => looseEqual(x[0], y[0], memo) && looseEqual(x[1], y[1], memo)
        )
      ) {
        return false;
      }
    }

    let keysA = ObjectKeys(a);
    let keysB = ObjectKeys(b);
    if (isTaA) {
      keysA = arrayFilter(keysA, (k) => !regExpTest(/^\d+$/, k));
      keysB = arrayFilter(keysB, (k) => !regExpTest(/^\d+$/, k));
    }
    if (keysA.length !== keysB.length) return false;
    for (let i = 0; i < keysA.length; i++) {
      const key = keysA[i];
      if (!hasOwn(b, key) || !looseEqual(a[key], b[key], memo)) {
        return false;
      }
    }
    return true;
  } finally {
    mapDelete(memo, a);
  }
}

function isDeepEqual(a, b) {
  return looseEqual(a, b, new Map());
}

module.exports = { isDeepEqual, isDeepStrictEqual };
