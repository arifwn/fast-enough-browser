// Query string parser and formatter (`querystring`).
'use strict';

const { codes } = require('internal/errors');
const { isAnyArrayBuffer, isArrayBufferView } = require('internal/util/types');
const { Buffer } = require('buffer');

const { create: ObjectCreate, keys: ObjectKeys } = Object;
const { isArray: ArrayIsArray } = Array;
const { isFinite: NumberIsFinite } = Number;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const arrayPush = uncurry(Array.prototype.push);
const strCharCodeAt = uncurry(String.prototype.charCodeAt);
const strIndexOf = uncurry(String.prototype.indexOf);
const strReplace = uncurry(String.prototype.replace);
const strSlice = uncurry(String.prototype.slice);
const BufferFrom = Buffer.from;
const BufferIsBuffer = Buffer.isBuffer;
const BufferAllocUnsafe = Buffer.allocUnsafe;
const encodeURIVal = encodeURIComponent;
const decodeURIVal = decodeURIComponent;

function hexNibble(code) {
  if (code >= 48 && code <= 57) return code - 48;
  if (code >= 65 && code <= 70) return code - 55;
  if (code >= 97 && code <= 102) return code - 87;
  return -1;
}

function escape(value) {
  const text = typeof value === 'string'
    ? value
    : (typeof value === 'object' ? String(value) : `${value}`);
  try {
    return encodeURIVal(text);
  } catch {
    throw new codes.ERR_INVALID_URI();
  }
}

function unescapeBuffer(input, decodeSpaces = false) {
  let source;
  if (typeof input === 'string') {
    source = input;
  } else if (BufferIsBuffer(input)) {
    source = input.toString('latin1');
  } else if (isArrayBufferView(input)) {
    return BufferFrom(input.buffer, input.byteOffset, input.byteLength);
  } else if (isAnyArrayBuffer(input) || ArrayIsArray(input)) {
    return BufferFrom(input);
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'first',
      ['string', 'Buffer', 'ArrayBuffer', 'Array', 'Array-like Object'],
      input
    );
  }
  const len = source.length;
  const buf = BufferAllocUnsafe(len);
  let written = 0;

  for (let i = 0; i < len; i++) {
    const ch = strCharCodeAt(source, i);
    if (decodeSpaces && ch === 43) {
      buf[written++] = 32;
      continue;
    }
    if (ch === 37 && i + 2 < len) {
      const hi = hexNibble(strCharCodeAt(source, i + 1));
      const lo = hexNibble(strCharCodeAt(source, i + 2));
      if (hi >= 0 && lo >= 0) {
        buf[written++] = (hi << 4) | lo;
        i += 2;
        continue;
      }
    }
    buf[written++] = ch & 0xff;
  }
  return buf.subarray(0, written);
}

function unescape(input, decodeSpaces = false) {
  try {
    return decodeURIVal(input);
  } catch {
    return unescapeBuffer(input, decodeSpaces).toString();
  }
}

function formatPrimitive(value) {
  if (typeof value === 'string') return value;
  if (typeof value === 'number') return NumberIsFinite(value) ? `${value}` : '';
  if (typeof value === 'bigint') return `${value}`;
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  return '';
}

function stringify(obj, sep = '&', eq = '=', options = undefined) {
  const separator = sep || '&';
  const assignment = eq || '=';
  const encoder = (options && typeof options.encodeURIComponent === 'function')
    ? options.encodeURIComponent
    : escape;

  if (obj === null || typeof obj !== 'object') return '';

  const keys = ObjectKeys(obj);
  const segments = [];
  for (let i = 0; i < keys.length; i++) {
    const rawKey = keys[i];
    const encodedKey = encoder(formatPrimitive(rawKey));
    const val = obj[rawKey];
    if (ArrayIsArray(val)) {
      for (let j = 0; j < val.length; j++) {
        arrayPush(segments, `${encodedKey}${assignment}${encoder(formatPrimitive(val[j]))}`);
      }
    } else {
      arrayPush(segments, `${encodedKey}${assignment}${encoder(formatPrimitive(val))}`);
    }
  }
  return segments.join(separator);
}

function parse(qs, sep = '&', eq = '=', options = undefined) {
  const result = ObjectCreate(null);
  if (typeof qs !== 'string' || qs.length === 0) return result;

  const separator = sep ? `${sep}` : '&';
  const assignment = eq ? `${eq}` : '=';
  const sepLen = separator.length;
  const eqLen = assignment.length;

  let limit = 1000;
  if (options && typeof options.maxKeys === 'number') {
    limit = options.maxKeys > 0 ? options.maxKeys : Infinity;
  }

  let decoder = unescape;
  let hasCustomDecoder = false;
  if (options && typeof options.decodeURIComponent === 'function') {
    decoder = options.decodeURIComponent;
    hasCustomDecoder = true;
  }

  let cursor = 0;
  let pairsSeen = 0;
  const totalLen = qs.length;

  while (cursor <= totalLen && pairsSeen !== limit) {
    const nextSep = strIndexOf(qs, separator, cursor);
    const segEnd = nextSep === -1 ? totalLen : nextSep;
    pairsSeen++;

    if (segEnd > cursor) {
      const seg = strSlice(qs, cursor, segEnd);
      const eqPos = strIndexOf(seg, assignment);
      let rawKey;
      let rawVal;
      if (eqPos >= 0) {
        rawKey = strSlice(seg, 0, eqPos);
        rawVal = strSlice(seg, eqPos + eqLen);
      } else {
        rawKey = seg;
        rawVal = '';
      }
      rawKey = strReplace(rawKey, /\+/g, '%20');
      rawVal = strReplace(rawVal, /\+/g, '%20');
      const key = hasCustomDecoder ? decoder(rawKey) : decoder(rawKey, false);
      const val = hasCustomDecoder ? decoder(rawVal) : decoder(rawVal, false);

      const existing = result[key];
      if (existing === undefined) {
        result[key] = val;
      } else if (ArrayIsArray(existing)) {
        arrayPush(existing, val);
      } else {
        result[key] = [existing, val];
      }
    }

    if (nextSep === -1) break;
    cursor = nextSep + sepLen;
  }
  return result;
}

module.exports = {
  unescapeBuffer,
  unescape,
  escape,
  stringify,
  encode: stringify,
  parse,
  decode: parse,
};
