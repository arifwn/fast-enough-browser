// The errors of sockets, shaped as Node's.
'use strict';

const { codes, E } = require('internal/errors');
const binding = internalBinding('tcp');
const { errorName, errorText } = binding;
const Error_ = Error;

// Node words this one with "or"; the shared entry words it with "and".
const missingArgs = codes.ERR_MISSING_ARGS;
E('ERR_MISSING_ARGS', 'The %s argument must be specified', TypeError);
const MissingOneOf = codes.ERR_MISSING_ARGS;
codes.ERR_MISSING_ARGS = missingArgs;

function missingOneOf(...names) {
  return new MissingOneOf(names.map((name) => `"${name}"`).join(' or '));
}

// Node shows the value as `inspect` does, the shared entry as `String`.
const invalidArgValue = codes.ERR_INVALID_ARG_VALUE;
E('ERR_INVALID_ARG_VALUE', (name, value, reason) => {
  const { inspect } = require('util');
  let shown = inspect(value);
  if (shown.length > 128) shown = `${shown.slice(0, 128)}...`;
  const kind = name.includes('.') ? 'property' : 'argument';
  return `The ${kind} '${name}' ${reason}. Received ${shown}`;
}, TypeError);
const InvalidOptions = codes.ERR_INVALID_ARG_VALUE;
codes.ERR_INVALID_ARG_VALUE = invalidArgValue;

function invalidOptions(value, reason = 'is invalid') {
  return new InvalidOptions('options', value, reason);
}

// A failed call: `read ECONNRESET`.
function errnoException(status, syscall) {
  const code = errorName(status);
  const error = new Error_(`${syscall} ${code}`);
  error.errno = status;
  error.code = code;
  error.syscall = syscall;
  return error;
}

// A failed call about an address: `connect ECONNREFUSED 127.0.0.1:1`.
function hostPortException(status, syscall, address, port, local) {
  const code = errorName(status);
  let details = '';
  if (port > 0) details = ` ${address}:${port}`;
  else if (address) details = ` ${address}`;
  if (local) details += ` - Local (${local})`;
  const error = new Error_(`${syscall} ${code}${details}`);
  error.errno = status;
  error.code = code;
  error.syscall = syscall;
  error.address = address;
  if (port) error.port = port;
  return error;
}

// As libuv words it: `listen EADDRINUSE: address already in use :::80`.
function uvException(status, syscall, address, port) {
  const code = errorName(status);
  let details = '';
  if (port > 0) details = ` ${address}:${port}`;
  else if (address) details = ` ${address}`;
  const error = new Error_(
    `${syscall} ${code}: ${errorText(status)}${details}`);
  error.code = code;
  error.errno = status;
  error.syscall = syscall;
  error.address = address;
  if (port) error.port = port;
  return error;
}

module.exports = {
  errnoException, hostPortException, invalidOptions, missingOneOf,
  uvException,
};
