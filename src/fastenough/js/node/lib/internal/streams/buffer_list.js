// Singly-linked buffer list for Readable streams (`internal/streams/buffer_list`).
'use strict';

const { Buffer } = require('buffer');

const { Symbol, Array } = globalThis;
const kInspect = Symbol.for('nodejs.util.inspect.custom');
const BufferAllocUnsafe = Buffer.allocUnsafe;
const BufferConcat = Buffer.concat;

class BufferList {
  constructor() {
    this.head = null;
    this.tail = null;
    this.length = 0;
  }

  push(v) {
    const entry = { data: v, next: null };
    if (this.length > 0) {
      this.tail.next = entry;
    } else {
      this.head = entry;
    }
    this.tail = entry;
    ++this.length;
  }

  unshift(v) {
    const entry = { data: v, next: this.head };
    if (this.length === 0) {
      this.tail = entry;
    }
    this.head = entry;
    ++this.length;
  }

  shift() {
    if (this.length === 0) return;
    const ret = this.head.data;
    if (this.length === 1) {
      this.head = this.tail = null;
    } else {
      this.head = this.head.next;
    }
    --this.length;
    return ret;
  }

  clear() {
    this.head = this.tail = null;
    this.length = 0;
  }

  join(s) {
    if (this.length === 0) return '';
    let p = this.head;
    let ret = `${p.data}`;
    while ((p = p.next) !== null) {
      ret += `${s}${p.data}`;
    }
    return ret;
  }

  concat(n) {
    if (this.length === 0) return BufferAllocUnsafe(0);
    const ret = BufferAllocUnsafe(n >>> 0);
    let p = this.head;
    let i = 0;
    while (p) {
      ret.set(p.data, i);
      i += p.data.length;
      p = p.next;
    }
    return ret;
  }

  // Consume `n` bytes or characters from the head of the list.
  consume(n, hasStrings) {
    const data = this.head.data;
    if (n < data.length) {
      const slice = data.slice(0, n);
      this.head.data = data.slice(n);
      return slice;
    }
    if (n === data.length) {
      return this.shift();
    }
    return hasStrings ? this._getString(n) : this._getBuffer(n);
  }

  first() {
    return this.head.data;
  }

  *_unshifted() {
    let p = this.head;
    while (p !== null) {
      yield p.data;
      p = p.next;
    }
  }

  toArray() {
    const out = new Array(this.length);
    let p = this.head;
    let i = 0;
    while (p !== null) {
      out[i++] = p.data;
      p = p.next;
    }
    return out;
  }

  _getString(n) {
    let ret = '';
    let p = this.head;
    let c = 0;
    do {
      const str = p.data;
      if (n > str.length) {
        ret += str;
        n -= str.length;
      } else {
        if (n === str.length) {
          ret += str;
          ++c;
          if (p.next) {
            this.head = p.next;
          } else {
            this.head = this.tail = null;
          }
        } else {
          ret += str.slice(0, n);
          this.head = p;
          p.data = str.slice(n);
        }
        break;
      }
      ++c;
    } while ((p = p.next) !== null);
    this.length -= c;
    return ret;
  }

  _getBuffer(n) {
    const ret = BufferAllocUnsafe(n);
    const retLen = n;
    let p = this.head;
    let c = 0;
    do {
      const buf = p.data;
      if (n > buf.length) {
        buf.copy(ret, retLen - n);
        n -= buf.length;
      } else {
        if (n === buf.length) {
          buf.copy(ret, retLen - n);
          ++c;
          if (p.next) {
            this.head = p.next;
          } else {
            this.head = this.tail = null;
          }
        } else {
          buf.copy(ret, retLen - n, 0, n);
          this.head = p;
          p.data = buf.subarray(n);
        }
        break;
      }
      ++c;
    } while ((p = p.next) !== null);
    this.length -= c;
    return ret;
  }

  [kInspect](depth, options) {
    const util = require('internal/util/inspect');
    return util.inspect(this.toArray(), {
      ...options,
      depth: options.depth === null ? null : depth - 1,
    });
  }
}

module.exports = BufferList;
