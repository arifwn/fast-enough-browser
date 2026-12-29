// ByteLengthQueuingStrategy and CountQueuingStrategy
// (`internal/webstreams/queuingstrategies`).
'use strict';

const { codes } = require('internal/errors');
const {
  customInspect,
  defineInterface,
  inspectAs,
  invalidThis,
} = require('internal/webstreams/util');

const NumberCtor = Number;
const kHighWaterMark = Symbol('kHighWaterMark');

// Both `size` functions are one per realm, named `size`, and no constructors
// (a method of an object literal is neither).
const { size: byteLengthSize } = {
  size(chunk) {
    return chunk.byteLength;
  },
};
const countSize = {
  size() {
    return 1;
  },
}.size;

function highWaterMarkFrom(init) {
  if (init === null || (typeof init !== 'object' && typeof init !== 'function')) {
    throw new codes.ERR_INVALID_ARG_TYPE('init', 'object', init);
  }
  const { highWaterMark } = init;
  if (highWaterMark === undefined) {
    throw new codes.ERR_MISSING_OPTION('init.highWaterMark');
  }
  return NumberCtor(highWaterMark);
}

class ByteLengthQueuingStrategy {
  constructor(init) {
    this[kHighWaterMark] = highWaterMarkFrom(init);
  }

  get highWaterMark() {
    if (this?.[kHighWaterMark] === undefined) {
      throw invalidThis('ByteLengthQueuingStrategy');
    }
    return this[kHighWaterMark];
  }

  get size() {
    if (this?.[kHighWaterMark] === undefined) {
      throw invalidThis('ByteLengthQueuingStrategy');
    }
    return byteLengthSize;
  }

  [customInspect](depth, options) {
    return inspectAs(this, { highWaterMark: this.highWaterMark }, depth, options);
  }
}
defineInterface(ByteLengthQueuingStrategy, 'ByteLengthQueuingStrategy',
                ['highWaterMark', 'size']);

class CountQueuingStrategy {
  constructor(init) {
    this[kHighWaterMark] = highWaterMarkFrom(init);
  }

  get highWaterMark() {
    if (this?.[kHighWaterMark] === undefined) {
      throw invalidThis('CountQueuingStrategy');
    }
    return this[kHighWaterMark];
  }

  get size() {
    if (this?.[kHighWaterMark] === undefined) {
      throw invalidThis('CountQueuingStrategy');
    }
    return countSize;
  }

  [customInspect](depth, options) {
    return inspectAs(this, { highWaterMark: this.highWaterMark }, depth, options);
  }
}
defineInterface(CountQueuingStrategy, 'CountQueuingStrategy',
                ['highWaterMark', 'size']);

module.exports = { ByteLengthQueuingStrategy, CountQueuingStrategy };
