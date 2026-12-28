// require('string_decoder'): stateful multi-byte character decoder.
'use strict';

const { Buffer } = require('buffer');
const { codes } = require('internal/errors');
const { isArrayBufferView } = require('internal/util/types');

const { apply: ReflectApply } = Reflect;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const toLowerCase = uncurry(String.prototype.toLowerCase);
const charCodeAt = uncurry(String.prototype.charCodeAt);
const strSlice = uncurry(String.prototype.slice);
const bufToString = uncurry(Buffer.prototype.toString);
const bufCopy = uncurry(Buffer.prototype.copy);
const bufFill = uncurry(Buffer.prototype.fill);

const kLastChar = Symbol('kLastChar');
const kLastNeed = Symbol('kLastNeed');
const kLastTotal = Symbol('kLastTotal');

function normalizeEncoding(enc) {
  if (enc === undefined) return 'utf8';
  const s = `${enc}`;
  switch (toLowerCase(s)) {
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

// -1 = continuation byte, -2 = invalid/other, 0 = ASCII,
// 2/3/4 = expected total UTF-8 sequence length.
function utf8CheckByte(byte) {
  if (byte <= 0x7f) return 0;
  if (byte >> 5 === 0x06) return 2;
  if (byte >> 4 === 0x0e) return 3;
  if (byte >> 3 === 0x1e) return 4;
  return byte >> 6 === 0x02 ? -1 : -2;
}

function utf8CheckIncomplete(self, buf, i) {
  let j = buf.length - 1;
  if (j < i) return 0;
  let nb = utf8CheckByte(buf[j]);
  if (nb >= 0) {
    if (nb > 0) self[kLastNeed] = nb - 1;
    return nb;
  }
  if (--j < i || nb === -2) return 0;
  nb = utf8CheckByte(buf[j]);
  if (nb >= 0) {
    if (nb > 0) self[kLastNeed] = nb - 2;
    return nb;
  }
  if (--j < i || nb === -2) return 0;
  nb = utf8CheckByte(buf[j]);
  if (nb >= 0) {
    if (nb > 0) {
      if (nb === 2) nb = 0;
      else self[kLastNeed] = nb - 3;
    }
    return nb;
  }
  return 0;
}

function utf8FillLast(buf) {
  const c = this[kLastChar];
  let p = this[kLastTotal] - this[kLastNeed];
  for (let i = 0; i < buf.length; i++) {
    if ((buf[i] & 0xc0) !== 0x80) {
      this[kLastNeed] = 0;
      this[kLastTotal] = 0;
      return `\ufffd${this.text(buf, i)}`;
    }
    c[p++] = buf[i];
    if (--this[kLastNeed] === 0) {
      const r = bufToString(c, 'utf8', 0, this[kLastTotal]);
      this[kLastTotal] = 0;
      return r + this.text(buf, i + 1);
    }
  }
  return '';
}

function utf8Text(buf, i) {
  const total = utf8CheckIncomplete(this, buf, i);
  if (!this[kLastNeed]) return bufToString(buf, 'utf8', i);
  this[kLastTotal] = total;
  const end = buf.length - (total - this[kLastNeed]);
  bufCopy(buf, this[kLastChar], 0, end);
  return bufToString(buf, 'utf8', i, end);
}

function utf8End(buf) {
  const r = buf && buf.length ? this.write(buf) : '';
  if (this[kLastNeed]) {
    this[kLastNeed] = 0;
    this[kLastTotal] = 0;
    return `${r}\ufffd`;
  }
  return r;
}

function utf16Text(buf, i) {
  if ((buf.length - i) % 2 === 0) {
    const r = bufToString(buf, 'utf16le', i);
    if (r) {
      const c = charCodeAt(r, r.length - 1);
      if (c >= 0xd800 && c <= 0xdbff) {
        this[kLastNeed] = 2;
        this[kLastTotal] = 4;
        this[kLastChar][0] = buf[buf.length - 2];
        this[kLastChar][1] = buf[buf.length - 1];
        return strSlice(r, 0, -1);
      }
    }
    return r;
  }
  this[kLastNeed] = 1;
  this[kLastTotal] = 2;
  this[kLastChar][0] = buf[buf.length - 1];
  return bufToString(buf, 'utf16le', i, buf.length - 1);
}

function utf16End(buf) {
  const r = buf && buf.length ? this.write(buf) : '';
  if (this[kLastNeed]) {
    const end = this[kLastTotal] - this[kLastNeed];
    this[kLastNeed] = 0;
    this[kLastTotal] = 0;
    return r + bufToString(this[kLastChar], 'utf16le', 0, end);
  }
  return r;
}

function base64Text(buf, i) {
  const n = (buf.length - i) % 3;
  if (n === 0) return bufToString(buf, this.encoding, i);
  this[kLastNeed] = 3 - n;
  this[kLastTotal] = 3;
  if (n === 1) {
    this[kLastChar][0] = buf[buf.length - 1];
  } else {
    this[kLastChar][0] = buf[buf.length - 2];
    this[kLastChar][1] = buf[buf.length - 1];
  }
  return bufToString(buf, this.encoding, i, buf.length - n);
}

function base64End(buf) {
  const r = buf && buf.length ? this.write(buf) : '';
  if (this[kLastNeed]) {
    const end = 3 - this[kLastNeed];
    this[kLastNeed] = 0;
    this[kLastTotal] = 0;
    return r + bufToString(this[kLastChar], this.encoding, 0, end);
  }
  return r;
}

function fillLast(buf) {
  if (this[kLastNeed] <= buf.length) {
    bufCopy(
      buf,
      this[kLastChar],
      this[kLastTotal] - this[kLastNeed],
      0,
      this[kLastNeed]
    );
    const r = bufToString(this[kLastChar], this.encoding, 0, this[kLastTotal]);
    const i = this[kLastNeed];
    this[kLastNeed] = 0;
    this[kLastTotal] = 0;
    return r + this.text(buf, i);
  }
  bufCopy(buf, this[kLastChar], this[kLastTotal] - this[kLastNeed], 0, buf.length);
  this[kLastNeed] -= buf.length;
  return '';
}

class StringDecoder {
  constructor(encoding) {
    const norm = normalizeEncoding(encoding);
    if (norm === undefined) {
      throw new codes.ERR_UNKNOWN_ENCODING(encoding);
    }
    this.encoding = norm;
    this[kLastChar] = bufFill(Buffer.allocUnsafeSlow(4), 0);
    this[kLastNeed] = 0;
    this[kLastTotal] = 0;

    switch (norm) {
      case 'utf16le':
        this.text = utf16Text;
        this.end = utf16End;
        break;
      case 'utf8':
        this.fillLast = utf8FillLast;
        this.text = utf8Text;
        this.end = utf8End;
        break;
      case 'base64':
      case 'base64url':
        this.text = base64Text;
        this.end = base64End;
        break;
      default:
        break;
    }
  }

  get lastChar() {
    return this[kLastChar];
  }

  get lastNeed() {
    return this[kLastNeed];
  }

  get lastTotal() {
    return this[kLastTotal];
  }

  write(buf) {
    if (typeof buf === 'string') return buf;
    if (!Buffer.isBuffer(buf)) {
      if (!isArrayBufferView(buf)) {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'buf',
          ['Buffer', 'TypedArray', 'DataView'],
          buf
        );
      }
      buf = Buffer.from(buf.buffer, buf.byteOffset, buf.byteLength);
    }
    if (buf.length === 0) return '';
    if (
      this.encoding === 'latin1' ||
      this.encoding === 'ascii' ||
      this.encoding === 'hex'
    ) {
      return bufToString(buf, this.encoding);
    }
    if (this[kLastNeed]) {
      return this.fillLast(buf);
    }
    return this.text(buf, 0);
  }

  end(buf) {
    return buf && buf.length ? this.write(buf) : '';
  }

  text(buf, i) {
    return bufToString(buf, this.encoding, i);
  }

  fillLast(buf) {
    return ReflectApply(fillLast, this, [buf]);
  }
}

module.exports = { StringDecoder };
