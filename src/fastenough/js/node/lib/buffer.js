// Node's Buffer class and buffer module utilities.
'use strict';

const { codes } = require('internal/errors');
const binding = internalBinding('buffer');

const {
  from: ArrayFrom,
  isArray: ArrayIsArray,
} = Array;
const {
  isView: ArrayBufferIsView,
} = ArrayBuffer;
const {
  isInteger: NumberIsInteger,
  isNaN: NumberIsNaN,
  MAX_SAFE_INTEGER,
} = Number;
const {
  defineProperty: ObjectDefineProperty,
  setPrototypeOf: ObjectSetPrototypeOf,
} = Object;
const { apply: ReflectApply } = Reflect;
const { toLowerCase: StringToLowerCase } = String.prototype;
const {
  set: Uint8ArraySet,
  subarray: Uint8ArraySubarray,
} = Uint8Array.prototype;
const ArrayBufferCtor = ArrayBuffer;
const DataViewCtor = DataView;
const Uint8ArrayCtor = Uint8Array;

const kMaxLength = MAX_SAFE_INTEGER;
const kStringMaxLength = 536870888;
const INSPECT_MAX_BYTES = 50;
const kInspectSymbol = Symbol.for('nodejs.util.inspect.custom');

const constants = {
  MAX_LENGTH: kMaxLength,
  MAX_STRING_LENGTH: kStringMaxLength,
};

let poolSize = 65536;
let allocPool;
let poolOffset = 0;
let warnedDeprecation = false;

function createPool() {
  allocPool = new ArrayBufferCtor(Buffer.poolSize);
  poolOffset = 0;
}

function alignPool() {
  if (poolOffset & 0x7) {
    poolOffset |= 0x7;
    poolOffset++;
  }
}

class FastBuffer extends Uint8Array {}

function Buffer(arg, encodingOrOffset, length) {
  // process does not exist yet on js-node-lib (runtime adds it); only warn
  // once if globalThis.process is present.
  if (
    !warnedDeprecation &&
    typeof globalThis.process === 'object' &&
    globalThis.process !== null &&
    typeof globalThis.process.emitWarning === 'function'
  ) {
    warnedDeprecation = true;
    globalThis.process.emitWarning(
      'Buffer() is deprecated due to security and usability issues. ' +
        'Please use the Buffer.alloc(), Buffer.allocUnsafe(), or ' +
        'Buffer.from() methods instead.',
      'DeprecationWarning',
      'DEP0005'
    );
  }
  if (typeof arg === 'number') {
    if (typeof encodingOrOffset === 'string') {
      throw new codes.ERR_INVALID_ARG_TYPE('string', 'string', arg);
    }
    return Buffer.alloc(arg);
  }
  return Buffer.from(arg, encodingOrOffset, length);
}

ObjectSetPrototypeOf(FastBuffer.prototype, Buffer.prototype);
ObjectSetPrototypeOf(Buffer.prototype, Uint8ArrayCtor.prototype);
ObjectSetPrototypeOf(Buffer, Uint8ArrayCtor);
Buffer.prototype.constructor = Buffer;

ObjectDefineProperty(Buffer, 'poolSize', {
  enumerable: true,
  configurable: true,
  get() {
    return poolSize;
  },
  set(v) {
    poolSize = v;
  },
});

function SlowBuffer(length) {
  if (typeof length !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('size', 'number', length);
  }
  return Buffer.allocUnsafeSlow(length);
}

SlowBuffer.prototype = Buffer.prototype;

function normalizeEncoding(enc) {
  if (enc === undefined) return 'utf8';
  if (typeof enc !== 'string') return undefined;
  switch (ReflectApply(StringToLowerCase, enc, [])) {
    case 'utf8':
    case 'utf-8':
      return 'utf8';
    case 'ucs2':
    case 'ucs-2':
    case 'utf16le':
    case 'utf-16le':
      return 'utf16le';
    case 'latin1':
    case 'binary':
      return 'latin1';
    case 'base64':
      return 'base64';
    case 'base64url':
      return 'base64url';
    case 'hex':
      return 'hex';
    case 'ascii':
      return 'ascii';
    default:
      return undefined;
  }
}

function normalizeEncodingOrThrow(enc) {
  const normalized = normalizeEncoding(enc);
  if (normalized === undefined) {
    throw new codes.ERR_UNKNOWN_ENCODING(enc);
  }
  return normalized;
}

function assertSize(size) {
  if (typeof size !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('size', 'number', size);
  }
  if (NumberIsNaN(size) || size < 0 || size > kMaxLength) {
    throw new codes.ERR_OUT_OF_RANGE(
      'size',
      `>= 0 && <= ${kMaxLength}`,
      size
    );
  }
}

function validateNumber(value, name) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
}

function validateInteger(value, name, min, max) {
  validateNumber(value, name);
  if (!NumberIsInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'an integer', value);
  }
  if (value < min || value > max) {
    throw new codes.ERR_OUT_OF_RANGE(name, `>= ${min} and <= ${max}`, value);
  }
}

function isAnyArrayBuffer(value) {
  if (value instanceof ArrayBufferCtor) return true;
  if (typeof SharedArrayBuffer === 'function' && value instanceof SharedArrayBuffer) {
    return true;
  }
  return false;
}

function fromString(string, encoding) {
  const enc = normalizeEncodingOrThrow(
    encoding === '' ? 'utf8' : encoding
  );
  if (string.length === 0) return new FastBuffer(0);
  const ab = binding.encode(string, enc);
  return new FastBuffer(ab);
}

function fromArrayBuffer(obj, byteOffset, length) {
  const maxLen = obj.byteLength;
  if (byteOffset === undefined) {
    byteOffset = 0;
  } else {
    validateNumber(byteOffset, 'byteOffset');
    if (byteOffset < 0 || byteOffset > maxLen) {
      throw new codes.ERR_BUFFER_OUT_OF_BOUNDS('offset');
    }
    byteOffset = Math.trunc(byteOffset);
  }
  if (length === undefined) {
    length = maxLen - byteOffset;
  } else {
    validateNumber(length, 'length');
    length = Math.trunc(length);
    if (length < 0 || byteOffset + length > maxLen) {
      throw new codes.ERR_BUFFER_OUT_OF_BOUNDS('length');
    }
  }
  return new FastBuffer(obj, byteOffset, length);
}

function fromArrayView(view) {
  if (view instanceof Uint8ArrayCtor) {
    const out = new FastBuffer(view.byteLength);
    ReflectApply(Uint8ArraySet, out, [view]);
    return out;
  }
  if (typeof view.length === 'number') {
    const len = view.length >>> 0;
    const out = new FastBuffer(len);
    for (let i = 0; i < len; i++) {
      out[i] = view[i] & 0xff;
    }
    return out;
  }
  const src = new Uint8ArrayCtor(view.buffer, view.byteOffset, view.byteLength);
  const out = new FastBuffer(src.byteLength);
  ReflectApply(Uint8ArraySet, out, [src]);
  return out;
}

function fromArrayLike(obj) {
  const len = obj.length >>> 0;
  const out = new FastBuffer(len);
  for (let i = 0; i < len; i++) {
    out[i] = obj[i] & 0xff;
  }
  return out;
}

Buffer.from = function from(value, encodingOrOffset, length) {
  if (typeof value === 'string') {
    return fromString(value, encodingOrOffset);
  }
  if (value !== null && typeof value === 'object') {
    if (isAnyArrayBuffer(value)) {
      return fromArrayBuffer(value, encodingOrOffset, length);
    }
    if (ArrayBufferIsView(value)) {
      return fromArrayView(value);
    }
    const valOf = value.valueOf && value.valueOf();
    if (valOf != null && valOf !== value) {
      if (typeof valOf === 'string') {
        return fromString(valOf, encodingOrOffset);
      }
      if (isAnyArrayBuffer(valOf)) {
        return fromArrayBuffer(valOf, encodingOrOffset, length);
      }
    }
    if (ArrayIsArray(value) || typeof value.length === 'number') {
      return fromArrayLike(value);
    }
    if (typeof value[Symbol.toPrimitive] === 'function') {
      const prim = value[Symbol.toPrimitive]('string');
      if (typeof prim === 'string') {
        return fromString(prim, encodingOrOffset);
      }
    }
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    'first argument',
    ['string', 'Buffer', 'ArrayBuffer', 'Array', 'Array-like Object'],
    value
  );
};

Buffer.of = function of(...items) {
  const out = new FastBuffer(items.length);
  for (let i = 0; i < items.length; i++) {
    out[i] = items[i] & 0xff;
  }
  return out;
};

Buffer.copyBytesFrom = function copyBytesFrom(view, offset, length) {
  if (!ArrayBufferIsView(view)) {
    throw new codes.ERR_INVALID_ARG_TYPE('view', ['TypedArray', 'DataView'], view);
  }
  const bytesPerElem = view.BYTES_PER_ELEMENT || 1;
  const startByte = offset === undefined ? 0 : Math.trunc(offset) * bytesPerElem;
  const lenBytes =
    length === undefined
      ? view.byteLength - startByte
      : Math.trunc(length) * bytesPerElem;
  if (startByte < 0 || startByte > view.byteLength) {
    throw new codes.ERR_BUFFER_OUT_OF_BOUNDS('offset');
  }
  if (lenBytes < 0 || startByte + lenBytes > view.byteLength) {
    throw new codes.ERR_BUFFER_OUT_OF_BOUNDS('length');
  }
  const src = new Uint8ArrayCtor(view.buffer, view.byteOffset + startByte, lenBytes);
  const out = new FastBuffer(lenBytes);
  ReflectApply(Uint8ArraySet, out, [src]);
  return out;
};

Buffer.alloc = function alloc(size, fill, encoding) {
  assertSize(size);
  if (fill !== undefined && fill !== 0) {
    if (size > 0) {
      const buf = new FastBuffer(size);
      return buf.fill(fill, 0, size, encoding === '' ? 'utf8' : encoding);
    }
    if (typeof fill === 'string' && encoding !== '') {
      normalizeEncodingOrThrow(encoding);
    }
  }
  return new FastBuffer(size);
};

Buffer.allocUnsafe = function allocUnsafe(size) {
  assertSize(size);
  if (size === 0) return new FastBuffer(0);
  if (size < Buffer.poolSize >>> 1) {
    if (allocPool === undefined || size > allocPool.byteLength - poolOffset) {
      createPool();
    }
    const b = new FastBuffer(allocPool, poolOffset, size);
    poolOffset += size;
    alignPool();
    return b;
  }
  return new FastBuffer(size);
};

Buffer.allocUnsafeSlow = function allocUnsafeSlow(size) {
  assertSize(size);
  return new FastBuffer(size);
};

Buffer.isBuffer = function isBuffer(b) {
  return b !== null && typeof b === 'object' && b instanceof Buffer;
};

Buffer.isEncoding = function isEncoding(encoding) {
  return typeof encoding === 'string' && normalizeEncoding(encoding) !== undefined;
};

Buffer.compare = function compare(buf1, buf2) {
  if (!(buf1 instanceof Uint8ArrayCtor)) {
    throw new codes.ERR_INVALID_ARG_TYPE('buf1', ['Buffer', 'Uint8Array'], buf1);
  }
  if (!(buf2 instanceof Uint8ArrayCtor)) {
    throw new codes.ERR_INVALID_ARG_TYPE('buf2', ['Buffer', 'Uint8Array'], buf2);
  }
  if (buf1 === buf2) return 0;
  return binding.compare(buf1, 0, buf1.byteLength, buf2, 0, buf2.byteLength);
};

Buffer.concat = function concat(list, totalLength) {
  if (!ArrayIsArray(list)) {
    throw new codes.ERR_INVALID_ARG_TYPE('list', 'Array', list);
  }
  if (totalLength !== undefined) {
    validateNumber(totalLength, 'length');
    if (NumberIsNaN(totalLength) || totalLength < 0 || totalLength > kMaxLength) {
      throw new codes.ERR_OUT_OF_RANGE(
        'length',
        `>= 0 && <= ${kMaxLength}`,
        totalLength
      );
    }
    totalLength = Math.trunc(totalLength);
  }
  if (list.length === 0) return new FastBuffer(0);

  let computed = 0;
  for (let i = 0; i < list.length; i++) {
    const item = list[i];
    if (!(item instanceof Uint8ArrayCtor)) {
      throw new codes.ERR_INVALID_ARG_TYPE(
        `list[${i}]`,
        ['Buffer', 'Uint8Array'],
        item
      );
    }
    computed += item.byteLength;
  }

  if (totalLength === undefined) {
    totalLength = computed;
  }
  const result = new FastBuffer(totalLength);
  let pos = 0;
  for (let i = 0; i < list.length; i++) {
    const buf = list[i];
    const remaining = totalLength - pos;
    if (remaining <= 0) break;
    if (buf.byteLength > remaining) {
      ReflectApply(Uint8ArraySet, result, [
        ReflectApply(Uint8ArraySubarray, buf, [0, remaining]),
        pos,
      ]);
      pos += remaining;
      break;
    }
    ReflectApply(Uint8ArraySet, result, [buf, pos]);
    pos += buf.byteLength;
  }
  return result;
};

Buffer.byteLength = function byteLength(string, encoding) {
  if (typeof string !== 'string') {
    if (ArrayBufferIsView(string) || isAnyArrayBuffer(string)) {
      return string.byteLength;
    }
    throw new codes.ERR_INVALID_ARG_TYPE(
      'string',
      ['string', 'Buffer', 'ArrayBuffer'],
      string
    );
  }
  if (string.length === 0) return 0;
  const enc = normalizeEncoding(encoding);
  if (enc === undefined || enc === 'utf8') {
    return binding.byteLengthUtf8(string);
  }
  if (enc === 'latin1' || enc === 'ascii') {
    return string.length;
  }
  if (enc === 'utf16le') {
    return string.length * 2;
  }
  if (enc === 'hex') {
    return string.length >>> 1;
  }
  if (enc === 'base64' || enc === 'base64url') {
    let len = string.length;
    if (len > 0 && string.charCodeAt(len - 1) === 61) {
      len--;
      if (len > 0 && string.charCodeAt(len - 1) === 61) len--;
    }
    return (len * 3) >>> 2;
  }
  return binding.encode(string, enc).byteLength;
};

// Prototype methods ----------------------------------------------------

function adjustIndex(index, len, def) {
  if (index === undefined) return def;
  let n = Number(index);
  if (NumberIsNaN(n)) return def;
  n = Math.trunc(n);
  if (n < 0) n += len;
  if (n < 0) return 0;
  if (n > len) return len;
  return n;
}

Buffer.prototype.toString = function toString(encoding, start, end) {
  const len = this.byteLength;
  const s = start === undefined ? 0 : adjustIndex(start, len, 0);
  const e = end === undefined ? len : adjustIndex(end, len, len);
  if (s >= e) return '';
  const enc = normalizeEncodingOrThrow(encoding);
  return binding.decode(this, s, e, enc);
};

Buffer.prototype.toLocaleString = Buffer.prototype.toString;

Buffer.prototype.toJSON = function toJSON() {
  return {
    type: 'Buffer',
    data: ArrayFrom(this),
  };
};

Buffer.prototype.equals = function equals(otherBuffer) {
  if (!(otherBuffer instanceof Uint8ArrayCtor)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'otherBuffer',
      ['Buffer', 'Uint8Array'],
      otherBuffer
    );
  }
  if (this === otherBuffer) return true;
  if (this.byteLength !== otherBuffer.byteLength) return false;
  return binding.compare(this, 0, this.byteLength, otherBuffer, 0, otherBuffer.byteLength) === 0;
};

Buffer.prototype.compare = function compare(
  target,
  targetStart = 0,
  targetEnd = target ? target.length : 0,
  sourceStart = 0,
  sourceEnd = this.length
) {
  if (!(target instanceof Uint8ArrayCtor)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'target',
      ['Buffer', 'Uint8Array'],
      target
    );
  }
  validateInteger(targetStart, 'targetStart', 0, kMaxLength);
  validateInteger(targetEnd, 'targetEnd', 0, target.length);
  validateInteger(sourceStart, 'sourceStart', 0, kMaxLength);
  validateInteger(sourceEnd, 'sourceEnd', 0, this.length);
  if (sourceStart >= sourceEnd) {
    return targetStart >= targetEnd ? 0 : -1;
  }
  if (targetStart >= targetEnd) {
    return 1;
  }
  return binding.compare(this, sourceStart, sourceEnd, target, targetStart, targetEnd);
};

Buffer.prototype.copy = function copy(
  target,
  targetStart = 0,
  sourceStart = 0,
  sourceEnd = this.length
) {
  if (!(target instanceof Uint8ArrayCtor)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'target',
      ['Buffer', 'Uint8Array'],
      target
    );
  }
  targetStart = targetStart === undefined ? 0 : Math.trunc(Number(targetStart));
  sourceStart = sourceStart === undefined ? 0 : Math.trunc(Number(sourceStart));
  sourceEnd = sourceEnd === undefined ? this.length : Math.trunc(Number(sourceEnd));

  if (targetStart < 0) {
    throw new codes.ERR_OUT_OF_RANGE('targetStart', '>= 0', targetStart);
  }
  if (sourceStart < 0) {
    throw new codes.ERR_OUT_OF_RANGE('sourceStart', '>= 0', sourceStart);
  }
  if (sourceEnd < 0) {
    throw new codes.ERR_OUT_OF_RANGE('sourceEnd', '>= 0', sourceEnd);
  }
  if (sourceStart >= this.length || targetStart >= target.length) return 0;
  if (sourceEnd <= sourceStart) return 0;
  if (sourceEnd > this.length) sourceEnd = this.length;

  let len = sourceEnd - sourceStart;
  const targetRemaining = target.length - targetStart;
  if (len > targetRemaining) len = targetRemaining;

  const slice = ReflectApply(Uint8ArraySubarray, this, [
    sourceStart,
    sourceStart + len,
  ]);
  ReflectApply(Uint8ArraySet, target, [slice, targetStart]);
  return len;
};

Buffer.prototype.subarray = function subarray(start, end) {
  const len = this.byteLength;
  const s = adjustIndex(start, len, 0);
  const e = adjustIndex(end, len, len);
  const newLen = e > s ? e - s : 0;
  return new FastBuffer(this.buffer, this.byteOffset + s, newLen);
};

Buffer.prototype.slice = function slice(start, end) {
  return this.subarray(start, end);
};

Buffer.prototype.fill = function fill(value, offset = 0, end = this.length, encoding) {
  if (typeof value === 'string') {
    if (typeof offset === 'string') {
      encoding = offset;
      offset = 0;
      end = this.length;
    } else if (typeof end === 'string') {
      encoding = end;
      end = this.length;
    }
    const enc = normalizeEncodingOrThrow(encoding);
    validateInteger(offset, 'offset', 0, this.length);
    validateInteger(end, 'end', 0, this.length);
    if (offset > end) {
      throw new codes.ERR_OUT_OF_RANGE('offset', `<= ${end}`, offset);
    }
    if (offset === end) return this;
    const pat = value.length === 0 ? new Uint8ArrayCtor(0) : binding.encode(value, enc);
    binding.fill(this, pat, offset, end);
    return this;
  }

  if (typeof offset === 'string') {
    offset = 0;
    end = this.length;
  } else if (typeof end === 'string') {
    end = this.length;
  }
  validateInteger(offset, 'offset', 0, this.length);
  validateInteger(end, 'end', 0, this.length);
  if (offset > end) {
    throw new codes.ERR_OUT_OF_RANGE('offset', `<= ${end}`, offset);
  }

  if (typeof value === 'number') {
    if (offset === end) return this;
    const pat = new Uint8ArrayCtor([value & 0xff]);
    binding.fill(this, pat, offset, end);
    return this;
  }

  if (value instanceof Uint8ArrayCtor) {
    if (value.byteLength === 0) {
      throw new codes.ERR_INVALID_ARG_VALUE('value', value);
    }
    if (offset === end) return this;
    binding.fill(this, value, offset, end);
    return this;
  }

  const num = Number(value) & 0xff;
  if (offset < end) {
    binding.fill(this, new Uint8ArrayCtor([num]), offset, end);
  }
  return this;
};

Buffer.prototype.write = function write(string, offset, length, encoding) {
  if (typeof string !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('string', 'string', string);
  }
  if (offset === undefined) {
    encoding = 'utf8';
    length = this.length;
    offset = 0;
  } else if (length === undefined && typeof offset === 'string') {
    encoding = offset;
    length = this.length;
    offset = 0;
  } else if (isFinite(offset)) {
    offset = offset >>> 0;
    if (isFinite(length)) {
      length = length >>> 0;
      if (encoding === undefined) encoding = 'utf8';
    } else {
      encoding = length;
      length = undefined;
    }
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE('offset', 'number', offset);
  }

  const remaining = this.length - offset;
  if (length === undefined || length > remaining) length = remaining;

  const enc = normalizeEncodingOrThrow(encoding);
  if (offset > this.length) {
    throw new codes.ERR_OUT_OF_RANGE('offset', `>= 0 and <= ${this.length}`, offset);
  }
  if (length <= 0 || string.length === 0) return 0;

  if (enc === 'utf8') {
    return binding.writeUtf8(this, string, offset, length);
  }
  if (enc === 'utf16le') {
    return binding.writeUtf16le(this, string, offset, length);
  }
  const encoded = new Uint8ArrayCtor(binding.encode(string, enc));
  const written = encoded.byteLength < length ? encoded.byteLength : length;
  const part = ReflectApply(Uint8ArraySubarray, encoded, [0, written]);
  ReflectApply(Uint8ArraySet, this, [part, offset]);
  return written;
};

function _bidirectionalIndexOf(buf, val, byteOffset, encoding, dir) {
  if (buf.byteLength === 0) {
    if (typeof val === 'string' && val.length === 0) return 0;
    if (val instanceof Uint8ArrayCtor && val.byteLength === 0) return 0;
    return -1;
  }

  if (typeof byteOffset === 'string') {
    encoding = byteOffset;
    byteOffset = undefined;
  } else if (byteOffset > 0x7fffffff) {
    byteOffset = 0x7fffffff;
  } else if (byteOffset < -0x80000000) {
    byteOffset = -0x80000000;
  }

  const enc = normalizeEncodingOrThrow(encoding);
  let needle;
  if (typeof val === 'number') {
    needle = new Uint8ArrayCtor([val & 0xff]);
  } else if (typeof val === 'string') {
    needle = val.length === 0 ? new Uint8ArrayCtor(0) : new Uint8ArrayCtor(binding.encode(val, enc));
  } else if (val instanceof Uint8ArrayCtor) {
    needle = val;
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'value',
      ['string', 'number', 'Buffer', 'Uint8Array'],
      val
    );
  }

  const len = buf.byteLength;
  let offset;
  if (byteOffset === undefined) {
    offset = dir ? 0 : len;
  } else {
    offset = Math.trunc(Number(byteOffset));
    if (NumberIsNaN(offset)) offset = dir ? 0 : len;
    if (offset < 0) offset += len;
    if (offset < 0) {
      if (!dir) return -1;
      offset = 0;
    }
    if (offset > len) offset = len;
  }

  const step = enc === 'utf16le' && typeof val === 'string' ? 2 : 1;
  return binding.indexOf(buf, needle, offset, !dir, step);
}

Buffer.prototype.indexOf = function indexOf(val, byteOffset, encoding) {
  return _bidirectionalIndexOf(this, val, byteOffset, encoding, true);
};

Buffer.prototype.lastIndexOf = function lastIndexOf(val, byteOffset, encoding) {
  return _bidirectionalIndexOf(this, val, byteOffset, encoding, false);
};

Buffer.prototype.includes = function includes(val, byteOffset, encoding) {
  return this.indexOf(val, byteOffset, encoding) !== -1;
};

function checkSwapSize(buf, n, msg) {
  if (buf.byteLength % n !== 0) {
    throw new codes.ERR_INVALID_BUFFER_SIZE(msg);
  }
}

Buffer.prototype.swap16 = function swap16() {
  checkSwapSize(this, 2, '16-bits');
  if (this.byteLength > 0) binding.swap(this, 2);
  return this;
};

Buffer.prototype.swap32 = function swap32() {
  checkSwapSize(this, 4, '32-bits');
  if (this.byteLength > 0) binding.swap(this, 4);
  return this;
};

Buffer.prototype.swap64 = function swap64() {
  checkSwapSize(this, 8, '64-bits');
  if (this.byteLength > 0) binding.swap(this, 8);
  return this;
};

// Numeric read / write methods ----------------------------------------

function checkOffset(offset, byteLength, bufLength) {
  if (offset === undefined) offset = 0;
  validateNumber(offset, 'offset');
  if (!NumberIsInteger(offset)) {
    throw new codes.ERR_OUT_OF_RANGE('offset', 'an integer', offset);
  }
  if (bufLength < byteLength) {
    throw new codes.ERR_BUFFER_OUT_OF_BOUNDS();
  }
  const max = bufLength - byteLength;
  if (offset < 0 || offset > max) {
    throw new codes.ERR_OUT_OF_RANGE('offset', `>= 0 and <= ${max}`, offset);
  }
  return offset;
}

function checkIntValue(value, min, max) {
  validateNumber(value, 'value');
  if (NumberIsNaN(value) || value < min || value > max) {
    throw new codes.ERR_OUT_OF_RANGE('value', `>= ${min} and <= ${max}`, value);
  }
  return Math.trunc(value);
}

Buffer.prototype.readUInt8 = function readUInt8(offset = 0) {
  offset = checkOffset(offset, 1, this.length);
  return this[offset];
};
Buffer.prototype.readUint8 = Buffer.prototype.readUInt8;

Buffer.prototype.readInt8 = function readInt8(offset = 0) {
  offset = checkOffset(offset, 1, this.length);
  const val = this[offset];
  return val & 0x80 ? val - 0x100 : val;
};

Buffer.prototype.readUInt16LE = function readUInt16LE(offset = 0) {
  offset = checkOffset(offset, 2, this.length);
  return this[offset] | (this[offset + 1] << 8);
};
Buffer.prototype.readUint16LE = Buffer.prototype.readUInt16LE;

Buffer.prototype.readUInt16BE = function readUInt16BE(offset = 0) {
  offset = checkOffset(offset, 2, this.length);
  return (this[offset] << 8) | this[offset + 1];
};
Buffer.prototype.readUint16BE = Buffer.prototype.readUInt16BE;

Buffer.prototype.readInt16LE = function readInt16LE(offset = 0) {
  offset = checkOffset(offset, 2, this.length);
  const val = this[offset] | (this[offset + 1] << 8);
  return val & 0x8000 ? val | 0xffff0000 : val;
};

Buffer.prototype.readInt16BE = function readInt16BE(offset = 0) {
  offset = checkOffset(offset, 2, this.length);
  const val = this[offset + 1] | (this[offset] << 8);
  return val & 0x8000 ? val | 0xffff0000 : val;
};

Buffer.prototype.readUInt32LE = function readUInt32LE(offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  return (
    (this[offset] |
      (this[offset + 1] << 8) |
      (this[offset + 2] << 16)) +
    this[offset + 3] * 0x1000000
  );
};
Buffer.prototype.readUint32LE = Buffer.prototype.readUInt32LE;

Buffer.prototype.readUInt32BE = function readUInt32BE(offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  return (
    this[offset] * 0x1000000 +
    ((this[offset + 1] << 16) |
      (this[offset + 2] << 8) |
      this[offset + 3])
  );
};
Buffer.prototype.readUint32BE = Buffer.prototype.readUInt32BE;

Buffer.prototype.readInt32LE = function readInt32LE(offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  return (
    this[offset] |
    (this[offset + 1] << 8) |
    (this[offset + 2] << 16) |
    (this[offset + 3] << 24)
  );
};

Buffer.prototype.readInt32BE = function readInt32BE(offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  return (
    (this[offset] << 24) |
    (this[offset + 1] << 16) |
    (this[offset + 2] << 8) |
    this[offset + 3]
  );
};

Buffer.prototype.readUIntLE = function readUIntLE(offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  offset = checkOffset(offset, byteLength, this.length);
  let val = this[offset];
  let mul = 1;
  let i = 0;
  while (++i < byteLength) {
    mul *= 0x100;
    val += this[offset + i] * mul;
  }
  return val;
};
Buffer.prototype.readUintLE = Buffer.prototype.readUIntLE;

Buffer.prototype.readUIntBE = function readUIntBE(offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  offset = checkOffset(offset, byteLength, this.length);
  let val = this[offset + --byteLength];
  let mul = 1;
  while (byteLength > 0) {
    mul *= 0x100;
    val += this[offset + --byteLength] * mul;
  }
  return val;
};
Buffer.prototype.readUintBE = Buffer.prototype.readUIntBE;

Buffer.prototype.readIntLE = function readIntLE(offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  offset = checkOffset(offset, byteLength, this.length);
  let val = this[offset];
  let mul = 1;
  let i = 0;
  while (++i < byteLength) {
    mul *= 0x100;
    val += this[offset + i] * mul;
  }
  mul *= 0x80;
  if (val >= mul) val -= mul * 2;
  return val;
};

Buffer.prototype.readIntBE = function readIntBE(offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  offset = checkOffset(offset, byteLength, this.length);
  let i = byteLength;
  let mul = 1;
  let val = this[offset + --i];
  while (i > 0) {
    mul *= 0x100;
    val += this[offset + --i] * mul;
  }
  mul *= 0x80;
  if (val >= mul) val -= mul * 2;
  return val;
};

Buffer.prototype.writeUInt8 = function writeUInt8(value, offset = 0) {
  value = checkIntValue(value, 0, 0xff);
  offset = checkOffset(offset, 1, this.length);
  this[offset] = value;
  return offset + 1;
};
Buffer.prototype.writeUint8 = Buffer.prototype.writeUInt8;

Buffer.prototype.writeInt8 = function writeInt8(value, offset = 0) {
  value = checkIntValue(value, -0x80, 0x7f);
  offset = checkOffset(offset, 1, this.length);
  this[offset] = value & 0xff;
  return offset + 1;
};

Buffer.prototype.writeUInt16LE = function writeUInt16LE(value, offset = 0) {
  value = checkIntValue(value, 0, 0xffff);
  offset = checkOffset(offset, 2, this.length);
  this[offset] = value & 0xff;
  this[offset + 1] = value >>> 8;
  return offset + 2;
};
Buffer.prototype.writeUint16LE = Buffer.prototype.writeUInt16LE;

Buffer.prototype.writeUInt16BE = function writeUInt16BE(value, offset = 0) {
  value = checkIntValue(value, 0, 0xffff);
  offset = checkOffset(offset, 2, this.length);
  this[offset] = value >>> 8;
  this[offset + 1] = value & 0xff;
  return offset + 2;
};
Buffer.prototype.writeUint16BE = Buffer.prototype.writeUInt16BE;

Buffer.prototype.writeInt16LE = function writeInt16LE(value, offset = 0) {
  value = checkIntValue(value, -0x8000, 0x7fff);
  offset = checkOffset(offset, 2, this.length);
  this[offset] = value & 0xff;
  this[offset + 1] = (value >>> 8) & 0xff;
  return offset + 2;
};

Buffer.prototype.writeInt16BE = function writeInt16BE(value, offset = 0) {
  value = checkIntValue(value, -0x8000, 0x7fff);
  offset = checkOffset(offset, 2, this.length);
  this[offset] = (value >>> 8) & 0xff;
  this[offset + 1] = value & 0xff;
  return offset + 2;
};

Buffer.prototype.writeUInt32LE = function writeUInt32LE(value, offset = 0) {
  value = checkIntValue(value, 0, 0xffffffff);
  offset = checkOffset(offset, 4, this.length);
  this[offset + 3] = value >>> 24;
  this[offset + 2] = (value >>> 16) & 0xff;
  this[offset + 1] = (value >>> 8) & 0xff;
  this[offset] = value & 0xff;
  return offset + 4;
};
Buffer.prototype.writeUint32LE = Buffer.prototype.writeUInt32LE;

Buffer.prototype.writeUInt32BE = function writeUInt32BE(value, offset = 0) {
  value = checkIntValue(value, 0, 0xffffffff);
  offset = checkOffset(offset, 4, this.length);
  this[offset] = value >>> 24;
  this[offset + 1] = (value >>> 16) & 0xff;
  this[offset + 2] = (value >>> 8) & 0xff;
  this[offset + 3] = value & 0xff;
  return offset + 4;
};
Buffer.prototype.writeUint32BE = Buffer.prototype.writeUInt32BE;

Buffer.prototype.writeInt32LE = function writeInt32LE(value, offset = 0) {
  value = checkIntValue(value, -0x80000000, 0x7fffffff);
  offset = checkOffset(offset, 4, this.length);
  this[offset] = value & 0xff;
  this[offset + 1] = (value >>> 8) & 0xff;
  this[offset + 2] = (value >>> 16) & 0xff;
  this[offset + 3] = (value >>> 24) & 0xff;
  return offset + 4;
};

Buffer.prototype.writeInt32BE = function writeInt32BE(value, offset = 0) {
  value = checkIntValue(value, -0x80000000, 0x7fffffff);
  offset = checkOffset(offset, 4, this.length);
  this[offset] = (value >>> 24) & 0xff;
  this[offset + 1] = (value >>> 16) & 0xff;
  this[offset + 2] = (value >>> 8) & 0xff;
  this[offset + 3] = value & 0xff;
  return offset + 4;
};

Buffer.prototype.writeUIntLE = function writeUIntLE(value, offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  const max = 2 ** (8 * byteLength) - 1;
  value = checkIntValue(value, 0, max);
  offset = checkOffset(offset, byteLength, this.length);
  let mul = 1;
  let i = 0;
  this[offset] = value & 0xff;
  while (++i < byteLength) {
    mul *= 0x100;
    this[offset + i] = (value / mul) & 0xff;
  }
  return offset + byteLength;
};
Buffer.prototype.writeUintLE = Buffer.prototype.writeUIntLE;

Buffer.prototype.writeUIntBE = function writeUIntBE(value, offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  const max = 2 ** (8 * byteLength) - 1;
  value = checkIntValue(value, 0, max);
  offset = checkOffset(offset, byteLength, this.length);
  let i = byteLength - 1;
  let mul = 1;
  this[offset + i] = value & 0xff;
  while (--i >= 0) {
    mul *= 0x100;
    this[offset + i] = (value / mul) & 0xff;
  }
  return offset + byteLength;
};
Buffer.prototype.writeUintBE = Buffer.prototype.writeUIntBE;

Buffer.prototype.writeIntLE = function writeIntLE(value, offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  const limit = 2 ** (8 * byteLength - 1);
  value = checkIntValue(value, -limit, limit - 1);
  offset = checkOffset(offset, byteLength, this.length);
  let u = value < 0 ? 2 ** (8 * byteLength) + value : value;
  let mul = 1;
  this[offset] = u % 256;
  for (let i = 1; i < byteLength; i++) {
    mul *= 256;
    this[offset + i] = Math.floor(u / mul) % 256;
  }
  return offset + byteLength;
};

Buffer.prototype.writeIntBE = function writeIntBE(value, offset, byteLength) {
  validateInteger(byteLength, 'byteLength', 1, 6);
  const limit = 2 ** (8 * byteLength - 1);
  value = checkIntValue(value, -limit, limit - 1);
  offset = checkOffset(offset, byteLength, this.length);
  let u = value < 0 ? 2 ** (8 * byteLength) + value : value;
  let mul = 1;
  this[offset + byteLength - 1] = u % 256;
  for (let i = byteLength - 2; i >= 0; i--) {
    mul *= 256;
    this[offset + i] = Math.floor(u / mul) % 256;
  }
  return offset + byteLength;
};

Buffer.prototype.readFloatLE = function readFloatLE(offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 4).getFloat32(0, true);
};

Buffer.prototype.readFloatBE = function readFloatBE(offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 4).getFloat32(0, false);
};

Buffer.prototype.readDoubleLE = function readDoubleLE(offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 8).getFloat64(0, true);
};

Buffer.prototype.readDoubleBE = function readDoubleBE(offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 8).getFloat64(0, false);
};

Buffer.prototype.writeFloatLE = function writeFloatLE(value, offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  new DataViewCtor(this.buffer, this.byteOffset + offset, 4).setFloat32(0, value, true);
  return offset + 4;
};

Buffer.prototype.writeFloatBE = function writeFloatBE(value, offset = 0) {
  offset = checkOffset(offset, 4, this.length);
  new DataViewCtor(this.buffer, this.byteOffset + offset, 4).setFloat32(0, value, false);
  return offset + 4;
};

Buffer.prototype.writeDoubleLE = function writeDoubleLE(value, offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  new DataViewCtor(this.buffer, this.byteOffset + offset, 8).setFloat64(0, value, true);
  return offset + 8;
};

Buffer.prototype.writeDoubleBE = function writeDoubleBE(value, offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  new DataViewCtor(this.buffer, this.byteOffset + offset, 8).setFloat64(0, value, false);
  return offset + 8;
};

const MIN_BIGINT64 = -(2n ** 63n);
const MAX_BIGINT64 = (2n ** 63n) - 1n;
const MAX_BIGUINT64 = (2n ** 64n) - 1n;

function checkBigIntBounds(value, min, max, rangeMsg) {
  if (typeof value !== 'bigint') {
    throw new TypeError('Cannot mix BigInt and other types, use explicit conversions');
  }
  if (value < min || value > max) {
    throw new codes.ERR_OUT_OF_RANGE('value', rangeMsg, `${value}n`);
  }
}

Buffer.prototype.readBigInt64LE = function readBigInt64LE(offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 8).getBigInt64(0, true);
};

Buffer.prototype.readBigInt64BE = function readBigInt64BE(offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 8).getBigInt64(0, false);
};

Buffer.prototype.readBigUInt64LE = function readBigUInt64LE(offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 8).getBigUint64(0, true);
};
Buffer.prototype.readBigUint64LE = Buffer.prototype.readBigUInt64LE;

Buffer.prototype.readBigUInt64BE = function readBigUInt64BE(offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  return new DataViewCtor(this.buffer, this.byteOffset + offset, 8).getBigUint64(0, false);
};
Buffer.prototype.readBigUint64BE = Buffer.prototype.readBigUInt64BE;

Buffer.prototype.writeBigInt64LE = function writeBigInt64LE(value, offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  checkBigIntBounds(value, MIN_BIGINT64, MAX_BIGINT64, '-(2n ** 63n) and < 2n ** 63n');
  new DataViewCtor(this.buffer, this.byteOffset + offset, 8).setBigInt64(0, value, true);
  return offset + 8;
};

Buffer.prototype.writeBigInt64BE = function writeBigInt64BE(value, offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  checkBigIntBounds(value, MIN_BIGINT64, MAX_BIGINT64, '-(2n ** 63n) and < 2n ** 63n');
  new DataViewCtor(this.buffer, this.byteOffset + offset, 8).setBigInt64(0, value, false);
  return offset + 8;
};

Buffer.prototype.writeBigUInt64LE = function writeBigUInt64LE(value, offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  checkBigIntBounds(value, 0n, MAX_BIGUINT64, '>= 0n and < 2n ** 64n');
  new DataViewCtor(this.buffer, this.byteOffset + offset, 8).setBigUint64(0, value, true);
  return offset + 8;
};
Buffer.prototype.writeBigUint64LE = Buffer.prototype.writeBigUInt64LE;

Buffer.prototype.writeBigUInt64BE = function writeBigUInt64BE(value, offset = 0) {
  offset = checkOffset(offset, 8, this.length);
  checkBigIntBounds(value, 0n, MAX_BIGUINT64, '>= 0n and < 2n ** 64n');
  new DataViewCtor(this.buffer, this.byteOffset + offset, 8).setBigUint64(0, value, false);
  return offset + 8;
};
Buffer.prototype.writeBigUint64BE = Buffer.prototype.writeBigUInt64BE;

Buffer.prototype[kInspectSymbol] = function inspect() {
  const max = INSPECT_MAX_BYTES;
  const shown = this.length > max ? max : this.length;
  let str = '';
  if (shown > 0) {
    str = binding.decode(this, 0, shown, 'hex').replace(/(.{2})(?=.)/g, '$1 ');
  }
  if (this.length > max) {
    const rem = this.length - max;
    str += ` ... ${rem} more byte${rem === 1 ? '' : 's'}`;
  }
  return `<Buffer ${str}>`;
};

// Module functions -----------------------------------------------------

function makeInvalidCharError(message) {
  const Base = typeof globalThis.DOMException === 'function' ? globalThis.DOMException : Error;
  const err = new Base(message, 'InvalidCharacterError');
  if (!(err instanceof Error)) {
    const fallback = new Error(message);
    fallback.name = 'InvalidCharacterError';
    fallback.code = 5;
    return fallback;
  }
  ObjectDefineProperty(err, 'name', { value: 'InvalidCharacterError', configurable: true });
  ObjectDefineProperty(err, 'code', { value: 5, configurable: true });
  return err;
}

function btoa(data) {
  const str = String(data);
  const bytes = new Uint8ArrayCtor(str.length);
  for (let i = 0; i < str.length; i++) {
    const code = str.charCodeAt(i);
    if (code > 0xff) {
      throw makeInvalidCharError('Invalid character');
    }
    bytes[i] = code;
  }
  return binding.decode(bytes, 0, bytes.length, 'base64');
}

function atob(data) {
  let str = String(data).replace(/[\t\n\f\r ]+/g, '');
  if (str.length % 4 === 1) {
    throw makeInvalidCharError('The string to be decoded is not correctly encoded.');
  }
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(str)) {
    throw makeInvalidCharError('Invalid character');
  }
  if (str.includes('=') && !/=+$/.test(str)) {
    throw makeInvalidCharError('Invalid character');
  }
  const ab = binding.encode(str, 'base64');
  return binding.decode(ab, 0, ab.byteLength, 'latin1');
}

function checkByteInput(input) {
  if (!ArrayBufferIsView(input) && !isAnyArrayBuffer(input)) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'input',
      ['ArrayBuffer', 'Buffer', 'TypedArray'],
      input
    );
  }
}

function isUtf8(input) {
  checkByteInput(input);
  return binding.isUtf8(input);
}

function isAscii(input) {
  checkByteInput(input);
  return binding.isAscii(input);
}

module.exports = {
  Buffer,
  SlowBuffer,
  kMaxLength,
  kStringMaxLength,
  INSPECT_MAX_BYTES,
  constants,
  atob,
  btoa,
  isUtf8,
  isAscii,
};
