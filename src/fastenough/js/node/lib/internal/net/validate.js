// Argument checks of `net` and `dns`.
'use strict';

const { codes } = require('internal/errors');

const TIMEOUT_MAX = 2 ** 31 - 1;

function validateString(value, name) {
  if (typeof value !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'string', value);
  }
}

function validateNumber(value, name) {
  if (typeof value !== 'number') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'number', value);
  }
}

function validateBoolean(value, name) {
  if (typeof value !== 'boolean') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'boolean', value);
  }
}

function validateFunction(value, name) {
  if (typeof value !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'Function', value);
  }
}

function validateObject(value, name) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'Object', value);
  }
}

function validatePort(port, name = 'Port', allowZero = true) {
  if ((typeof port !== 'number' && typeof port !== 'string') ||
      (typeof port === 'string' && port.trim().length === 0) ||
      +port !== (+port >>> 0) || port > 0xffff || (port === 0 && !allowZero)) {
    throw new codes.ERR_SOCKET_BAD_PORT(name, port, allowZero);
  }
  return port | 0;
}

// A timeout in milliseconds, as `socket.setTimeout` takes it.
function timerDuration(value, name) {
  validateNumber(value, name);
  if (!(value >= 0 && value < Infinity)) {
    throw new codes.ERR_OUT_OF_RANGE(name, 'a non-negative finite number', value);
  }
  if (value > TIMEOUT_MAX) {
    require('process').emitWarning(
      `${value} does not fit into a 32-bit signed integer.` +
      `\nTimer duration was truncated to ${TIMEOUT_MAX}.`,
      'TimeoutOverflowWarning');
    return TIMEOUT_MAX;
  }
  return value;
}

module.exports = {
  timerDuration, validateBoolean, validateFunction, validateNumber,
  validateObject, validatePort, validateString,
};
