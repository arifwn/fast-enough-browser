// require('tls'): TLS over `net` and any other `Duplex`, with Python's `ssl`.
'use strict';

const { TLSSocket, connect } = require('internal/tls/socket');
const {
  SecureContext, createSecureContext, convertALPNProtocols, defaults,
} = require('internal/tls/secure_context');
const { checkServerIdentity } = require('internal/tls/identity');
const { Server, createServer } = require('internal/tls/server');
const { codes } = require('internal/errors');
const binding = internalBinding('tls');

const { JSON, Object } = globalThis;
const { parse } = JSON;
const { defineProperty, freeze } = Object;

function getCiphers() {
  return parse(binding.ciphers());
}

let roots;
function rootCertificates() {
  roots ??= freeze(parse(binding.roots()));
  return roots;
}

function getCACertificates(type = 'default') {
  if (typeof type !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('type', 'string', type);
  }
  if (type === 'default' || type === 'system' || type === 'bundled') {
    return rootCertificates();
  }
  if (type === 'extra') return freeze([]);
  throw new codes.ERR_INVALID_ARG_VALUE('type', type);
}

module.exports = {
  CLIENT_RENEG_LIMIT: 3,
  CLIENT_RENEG_WINDOW: 600,
  DEFAULT_CIPHERS: 'DEFAULT:!aNULL:!eNULL',
  checkServerIdentity,
  connect,
  convertALPNProtocols,
  createSecureContext,
  createServer,
  getCACertificates,
  getCiphers,
  SecureContext,
  Server,
  TLSSocket,
};

for (const [name, key] of [
  ['DEFAULT_ECDH_CURVE', 'ecdhCurve'], ['DEFAULT_MIN_VERSION', 'minVersion'],
  ['DEFAULT_MAX_VERSION', 'maxVersion'],
]) {
  defineProperty(module.exports, name, {
    configurable: true,
    enumerable: true,
    get: () => defaults[key],
    set: (value) => { defaults[key] = value; },
  });
}

defineProperty(module.exports, 'rootCertificates', {
  configurable: true, enumerable: true, get: rootCertificates,
});
