// Default and option highWaterMark management (`internal/streams/state`).
'use strict';

const { codes } = require('internal/errors');

const { Number, Math } = globalThis;
const { isInteger: NumberIsInteger, MAX_SAFE_INTEGER } = Number;
const { floor: MathFloor } = Math;

let defaultHighWaterMarkBytes = 64 * 1024;
let defaultHighWaterMarkObjects = 16;

function getDefaultHighWaterMark(objectMode) {
  return objectMode ? defaultHighWaterMarkObjects : defaultHighWaterMarkBytes;
}

function setDefaultHighWaterMark(objectMode, value) {
  if (typeof objectMode !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE('objectMode', 'boolean', objectMode);
  }
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE('value', 'number', value);
  }
  if (!NumberIsInteger(value)) {
    throw new codes.ERR_OUT_OF_RANGE('value', 'an integer', value);
  }
  if (value < 0 || value > MAX_SAFE_INTEGER) {
    throw new codes.ERR_OUT_OF_RANGE(
      'value',
      `>= 0 && <= ${MAX_SAFE_INTEGER}`,
      value
    );
  }
  if (objectMode) {
    defaultHighWaterMarkObjects = value;
  } else {
    defaultHighWaterMarkBytes = value;
  }
}

function highWaterMarkFrom(options, isDuplex, duplexKey) {
  return options.highWaterMark != null
    ? options.highWaterMark
    : isDuplex
      ? options[duplexKey]
      : null;
}

function getHighWaterMark(state, options, duplexKey, isDuplex) {
  const hwm = highWaterMarkFrom(options, isDuplex, duplexKey);
  if (hwm != null) {
    if (!NumberIsInteger(hwm) || hwm < 0) {
      const name = isDuplex ? `options.${duplexKey}` : 'options.highWaterMark';
      throw new codes.ERR_INVALID_ARG_VALUE(name, hwm);
    }
    return MathFloor(hwm);
  }
  return getDefaultHighWaterMark(state.objectMode);
}

module.exports = {
  getDefaultHighWaterMark,
  setDefaultHighWaterMark,
  getHighWaterMark,
};
