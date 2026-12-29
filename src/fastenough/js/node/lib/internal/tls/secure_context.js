// `tls.createSecureContext` (`internal/tls/secure_context`): the options
// that say who we are and whom we trust, checked here and handed to the
// binding, which keeps one `ssl.SSLContext` for each set of them.
'use strict';

const { codes } = require('internal/errors');
const { fromBinding } = require('internal/tls/errors');
const { Buffer } = require('buffer');
const { isArrayBufferView } = require('internal/util/types');
const process = require('process');
const binding = internalBinding('tls');

const { Array, JSON, Number, Object } = globalThis;
const { isArray } = Array;
const { stringify } = JSON;
const { from: bufferFrom, byteLength, concat, alloc } = Buffer;

const VERSIONS = ['TLSv1', 'TLSv1.1', 'TLSv1.2', 'TLSv1.3'];
const METHOD_VERSIONS = {
  __proto__: null, TLSv1: 'TLSv1', TLSv1_1: 'TLSv1.1', TLSv1_2: 'TLSv1.2',
};

// What `tls.DEFAULT_*` read and write.
const defaults = {
  minVersion: 'TLSv1.2',
  maxVersion: 'TLSv1.3',
  ciphers: null,
  ecdhCurve: 'auto',
};

let extraPath;
let extraRead = false;

// `NODE_EXTRA_CA_CERTS`, read once, with Node's warning if it cannot be.
function extraCertificates() {
  if (extraRead) return extraPath;
  extraRead = true;
  const path = process.env.NODE_EXTRA_CA_CERTS;
  if (!path) return null;
  const full = require('path').resolve(path);
  const problem = binding.checkExtra(full);
  if (problem === undefined) extraPath = full;
  else {
    process.stderr.write(
      `Warning: Ignoring extra certs from \`${path}\`, load failed: ${problem}\n`);
  }
  return extraPath;
}

// One PEM value as a string.
function pemString(value, name) {
  if (typeof value === 'string') return value;
  if (isArrayBufferView(value)) {
    return bufferFrom(value.buffer, value.byteOffset, value.byteLength)
      .toString('latin1');
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    name, ['string', 'Buffer', 'TypedArray', 'DataView'], value);
}

function pemList(value, name) {
  if (!value) return [];
  const list = isArray(value) ? value : [value];
  const result = [];
  for (const item of list) result.push(pemString(item, name));
  return result;
}

function keyList(value, passphrase) {
  if (!value) return [];
  const list = isArray(value) ? value : [value];
  const result = [];
  for (const item of list) {
    if (item && typeof item === 'object' && !isArrayBufferView(item)) {
      const secret = item.passphrase ?? passphrase;
      if (secret !== undefined && secret !== null) {
        string(secret, 'options.passphrase');
      }
      result.push([pemString(item.pem, 'options.key'), secret ?? null]);
    } else {
      result.push([pemString(item, 'options.key'), passphrase ?? null]);
    }
  }
  return result;
}

function string(value, name) {
  if (typeof value !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'string', value);
  }
}

function versions(options) {
  let { minVersion, maxVersion } = options;
  const method = options.secureProtocol;
  if (method) {
    for (const version of [minVersion, maxVersion]) {
      if (version) {
        throw new codes.ERR_TLS_PROTOCOL_VERSION_CONFLICT(version, method);
      }
    }
    string(method, 'options.secureProtocol');
    const found = /^(TLSv1(?:_[12])?|TLS|SSLv23|SSLv[23])(?:_client|_server)?_method$/
      .exec(method);
    if (!found) {
      throw new codes.ERR_TLS_INVALID_PROTOCOL_METHOD(`Unknown method: ${method}`);
    }
    if (found[1] === 'SSLv2' || found[1] === 'SSLv3') {
      throw new codes.ERR_TLS_INVALID_PROTOCOL_METHOD(
        `${found[1]} methods disabled`);
    }
    const only = METHOD_VERSIONS[found[1]];
    minVersion = only ?? 'TLSv1';
    maxVersion = only ?? 'TLSv1.3';
  }
  minVersion ||= defaults.minVersion;
  maxVersion ||= defaults.maxVersion;
  if (!VERSIONS.includes(minVersion)) {
    throw new codes.ERR_TLS_INVALID_PROTOCOL_VERSION(minVersion, 'minimum');
  }
  if (!VERSIONS.includes(maxVersion)) {
    throw new codes.ERR_TLS_INVALID_PROTOCOL_VERSION(maxVersion, 'maximum');
  }
  return [minVersion, maxVersion];
}

// `options` as the binding takes them, less the role.
function normalize(options) {
  const {
    passphrase, ciphers, ecdhCurve, secureOptions, honorCipherOrder,
  } = options;
  for (const name of ['pfx', 'privateKeyEngine', 'privateKeyIdentifier',
    'sigalgs', 'dhparam', 'clientCertEngine']) {
    // Better to say so than to leave out what guards the connection.
    if (options[name]) {
      throw new codes.ERR_NOT_SUPPORTED_YET(`tls option "${name}"`);
    }
  }
  if (ciphers !== undefined && ciphers !== null) {
    string(ciphers, 'options.ciphers');
  }
  if (passphrase !== undefined && passphrase !== null) {
    string(passphrase, 'options.passphrase');
  }
  if (ecdhCurve !== undefined) string(ecdhCurve, 'options.ecdhCurve');
  if (secureOptions !== undefined && secureOptions !== null &&
      !Number.isInteger(secureOptions)) {
    throw new codes.ERR_INVALID_ARG_TYPE('options.secureOptions', 'integer',
                                         secureOptions);
  }
  const ca = options.ca ? pemList(options.ca, 'options.ca').join('\n') : null;
  const certs = pemList(options.cert, 'options.cert');
  const keys = keyList(options.key, passphrase);
  const crl = pemList(options.crl, 'options.crl').join('\n');
  const [min, max] = versions(options);
  const curve = ecdhCurve ?? defaults.ecdhCurve;
  return {
    ca, certs, keys, crl, min, max,
    ciphers: ciphers ?? defaults.ciphers,
    ecdh: curve === 'auto' ? null : curve,
    options: secureOptions ?? 0,
    honor: !!honorCipherOrder,
  };
}

class SecureContext {
  #settings;
  #made = { __proto__: null };

  constructor(options = {}) {
    this.#settings = normalize(options);
    // Bad certificates and keys are reported now.
    this.native(false, 'required', []);
  }

  // The binding's context for one role.
  native(server, verify, alpn) {
    const key = stringify([server, verify, alpn]);
    let found = this.#made[key];
    if (found === undefined) {
      const settings = this.#settings;
      const extra = settings.ca === null ? extraCertificates() ?? null : null;
      found = binding.context(
        stringify({ ...settings, extra, server, verify, alpn }));
      if (typeof found === 'string') throw fromBinding(found).error;
      this.#made[key] = found;
    }
    return found;
  }
}

function createSecureContext(options) {
  return new SecureContext(options ?? {});
}

// Node's words, under the code of `ERR_OUT_OF_RANGE`.
function tooLong(index, length) {
  const error = new codes.ERR_OUT_OF_RANGE('protocol', '<= 255', length);
  Object.defineProperty(error, 'message', {
    configurable: true, enumerable: false, writable: true,
    value: `The byte length of the protocol at index ${index} exceeds the ` +
      `maximum length. It must be <= 255. Received ${length}`,
  });
  return error;
}

// `ALPNProtocols` in the wire format, as `out.ALPNProtocols`.
function convertALPNProtocols(protocols, out) {
  if (isArray(protocols)) {
    const parts = [];
    let index = 0;
    for (const protocol of protocols) {
      const length = byteLength(protocol);
      if (length > 255) {
        throw tooLong(index, length);
      }
      parts.push(bufferFrom([length]), bufferFrom(protocol));
      index++;
    }
    out.ALPNProtocols = concat(parts);
  } else if (isArrayBufferView(protocols)) {
    const copy = alloc(protocols.byteLength);
    copy.set(bufferFrom(protocols.buffer, protocols.byteOffset,
                        protocols.byteLength));
    out.ALPNProtocols = copy;
  }
}

// The names in a wire-format list.
function protocolNames(wire) {
  const names = [];
  if (wire === undefined) return names;
  for (let at = 0; at < wire.length; at += wire[at] + 1) {
    names.push(wire.toString('latin1', at + 1, at + 1 + wire[at]));
  }
  return names;
}

// The given option as a list of names.
function alpnNames(protocols) {
  const out = {};
  if (protocols) convertALPNProtocols(protocols, out);
  return protocolNames(out.ALPNProtocols);
}

module.exports = {
  SecureContext, alpnNames, convertALPNProtocols, createSecureContext,
  defaults,
};
