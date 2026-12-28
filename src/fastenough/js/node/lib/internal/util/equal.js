// util.isDeepStrictEqual (`internal/util/equal`).
'use strict';

const types = require('internal/util/types');
const {
  keys: ObjectKeys, getPrototypeOf, getOwnPropertySymbols,
  is: ObjectIs, prototype: ObjectPrototype,
} = Object;
const { apply } = Reflect;
const hasEnumerable = (object, key) =>
  apply(ObjectPrototype.propertyIsEnumerable, object, [key]);
const toTag = (value) => apply(ObjectPrototype.toString, value, []);

function ownKeys(value) {
  const keys = ObjectKeys(value);
  const symbols = getOwnPropertySymbols(value);
  for (let i = 0; i < symbols.length; i++) {
    if (hasEnumerable(value, symbols[i])) keys.push(symbols[i]);
  }
  return keys;
}

function sameData(a, b) {
  const x = new Uint8Array(a.buffer ?? a, a.byteOffset ?? 0, a.byteLength);
  const y = new Uint8Array(b.buffer ?? b, b.byteOffset ?? 0, b.byteLength);
  if (x.length !== y.length) return false;
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

// Set items and Map entries have no order: match each with an unused one.
function sameMembers(a, b, equal) {
  const left = [];
  for (const item of b) left.push(item);
  for (const item of a) {
    const found = left.findIndex((other) => equal(item, other));
    if (found === -1) return false;
    left.splice(found, 1);
  }
  return true;
}

function deepEqual(a, b, memo) {
  if (ObjectIs(a, b)) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null ||
      b === null) {
    return false;
  }
  if (getPrototypeOf(a) !== getPrototypeOf(b) || toTag(a) !== toTag(b)) {
    return false;
  }
  const seen = memo.get(a);
  if (seen !== undefined) return seen === b;
  if (Array.isArray(a)) {
    if (!Array.isArray(b) || a.length !== b.length) return false;
  } else if (types.isDate(a)) {
    if (!ObjectIs(a.getTime(), b.getTime())) return false;
  } else if (types.isRegExp(a)) {
    if (a.source !== b.source || a.flags !== b.flags ||
        a.lastIndex !== b.lastIndex) return false;
  } else if (types.isBoxedPrimitive(a)) {
    if (!ObjectIs(a.valueOf(), b.valueOf())) return false;
  } else if (types.isAnyArrayBuffer(a) || types.isArrayBufferView(a)) {
    if (!sameData(a, b)) return false;
  } else if (types.isNativeError(a) || a instanceof Error) {
    if (a.message !== b.message || a.name !== b.name ||
        !deepEqual(a.cause, b.cause, memo)) return false;
  } else if (types.isPromise(a) || types.isWeakMap(a) || types.isWeakSet(a)) {
    return false;
  }
  memo.set(a, b);
  try {
    if (types.isSet(a)) {
      if (a.size !== b.size ||
          !sameMembers(a, b, (x, y) => deepEqual(x, y, memo))) return false;
    } else if (types.isMap(a)) {
      if (a.size !== b.size ||
          !sameMembers(a, b, (x, y) => deepEqual(x[0], y[0], memo) &&
                                       deepEqual(x[1], y[1], memo))) {
        return false;
      }
    }
    let keys = ownKeys(a);
    let others = ownKeys(b);
    if (types.isTypedArray(a)) {
      keys = keys.filter((key) => !/^\d+$/.test(key));
      others = others.filter((key) => !/^\d+$/.test(key));
    }
    if (keys.length !== others.length) return false;
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      if (!hasEnumerable(b, key) || !deepEqual(a[key], b[key], memo)) {
        return false;
      }
    }
    return true;
  } finally {
    memo.delete(a);
  }
}

module.exports = {
  isDeepStrictEqual: (a, b) => deepEqual(a, b, new Map()),
};
