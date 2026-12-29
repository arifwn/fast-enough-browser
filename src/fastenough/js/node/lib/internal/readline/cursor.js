// The cursor escapes of `readline`: clearLine, clearScreenDown, cursorTo and
// moveCursor, on any writable stream.
'use strict';

const { codes } = require('internal/errors');
const { nextTick } = require('process');

const { Number } = globalThis;
const { isNaN: NumberIsNaN } = Number;

function checkCallback(callback) {
  if (callback !== undefined && typeof callback !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
  }
}

function nothing(callback) {
  if (typeof callback === 'function') nextTick(callback, null);
  return true;
}

const lineSequence = (dir) =>
  (dir < 0 ? '\x1b[1K' : dir > 0 ? '\x1b[0K' : '\x1b[2K');

const columnSequence = (x, y) =>
  (typeof y !== 'number' ? `\x1b[${x + 1}G` : `\x1b[${y + 1};${x + 1}H`);

function moveSequence(dx, dy) {
  let data = '';
  if (dx < 0) data += `\x1b[${-dx}D`;
  else if (dx > 0) data += `\x1b[${dx}C`;
  if (dy < 0) data += `\x1b[${-dy}A`;
  else if (dy > 0) data += `\x1b[${dy}B`;
  return data;
}

function clearLine(stream, dir, callback) {
  checkCallback(callback);
  if (stream === null || stream === undefined) return nothing(callback);
  return stream.write(lineSequence(dir), callback);
}

function clearScreenDown(stream, callback) {
  checkCallback(callback);
  if (stream === null || stream === undefined) return nothing(callback);
  return stream.write('\x1b[0J', callback);
}

function cursorTo(stream, x, y, callback) {
  checkCallback(callback);
  if (typeof y === 'function') {
    callback = y;
    y = undefined;
  }
  if (NumberIsNaN(x)) throw new codes.ERR_INVALID_ARG_VALUE('x', x);
  if (NumberIsNaN(y)) throw new codes.ERR_INVALID_ARG_VALUE('y', y);
  if (stream == null || (typeof x !== 'number' && typeof y !== 'number')) {
    return nothing(callback);
  }
  if (typeof x !== 'number') throw new codes.ERR_INVALID_CURSOR_POS();
  return stream.write(columnSequence(x, y), callback);
}

function moveCursor(stream, dx, dy, callback) {
  checkCallback(callback);
  if (stream == null || !(dx || dy)) return nothing(callback);
  return stream.write(moveSequence(dx, dy), callback);
}

module.exports = {
  clearLine, clearScreenDown, cursorTo, moveCursor,
  lineSequence, columnSequence, moveSequence,
};
