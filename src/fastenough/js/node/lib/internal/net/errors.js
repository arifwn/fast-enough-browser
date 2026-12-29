// The errors of sockets, shaped as Node's.
'use strict';

const { codes } = require('internal/errors');
const binding = internalBinding('tcp');
const { errorName, errorText } = binding;
const Error_ = Error;

// Node's "a" or "b" form of a missing argument.
function missingOneOf(...names) {
  return new codes.ERR_MISSING_ARGS(names);
}

function invalidOptions(value, reason = 'is invalid') {
  return new codes.ERR_INVALID_ARG_VALUE('options', value, reason);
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
