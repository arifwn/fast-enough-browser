// The certificate objects of `getPeerCertificate` and `getCertificate`
// (`internal/tls/certificate`), from the fields the binding reads.
'use strict';

const { Buffer } = require('buffer');
const { Object } = globalThis;
const { create } = Object;
const { from: bufferFrom } = Buffer;

function attributes(pairs) {
  const result = create(null);
  for (const [key, value] of pairs) {
    if (result[key] === undefined) result[key] = value;
    else result[key] = [].concat(result[key], value);
  }
  return result;
}

function toObject(found) {
  let infoAccess;
  if (found.infoAccess !== undefined) {
    infoAccess = create(null);
    for (const key of Object.keys(found.infoAccess)) {
      infoAccess[key] = found.infoAccess[key];
    }
  }
  return {
    subject: attributes(found.subject),
    issuer: attributes(found.issuer),
    subjectaltname: found.subjectaltname,
    infoAccess,
    ca: found.ca,
    modulus: found.modulus,
    exponent: found.exponent,
    pubkey: found.pubkey === undefined
      ? undefined : bufferFrom(found.pubkey, 'base64'),
    bits: found.bits,
    valid_from: found.valid_from,
    valid_to: found.valid_to,
    fingerprint: found.fingerprint,
    fingerprint256: found.fingerprint256,
    fingerprint512: found.fingerprint512,
    ext_key_usage: found.ext_key_usage,
    serialNumber: found.serialNumber,
    raw: bufferFrom(found.raw, 'base64'),
    asn1Curve: found.asn1Curve,
    nistCurve: found.nistCurve ?? undefined,
  };
}

// The peer's chain, leaf first; `detailed` links each to its issuer, and a
// root to itself.
function chainObject(chain, detailed) {
  if (chain.length === 0) return {};
  if (!detailed) return toObject(chain[0]);
  const objects = chain.map(toObject);
  for (let i = 0; i < objects.length - 1; i++) {
    objects[i].issuerCertificate = objects[i + 1];
  }
  const last = objects.length - 1;
  if (chain[last].selfIssued) objects[last].issuerCertificate = objects[last];
  return objects[0];
}

// OpenSSL's name of a cipher suite as the RFCs name it.
function standardName(name) {
  if (name.startsWith('TLS_')) return name;
  const found = /^(?:(ECDHE|DHE)-(RSA|ECDSA|DSS)-)?(AES(?:128|256)|CHACHA20|CAMELLIA(?:128|256)|ARIA(?:128|256))-(?:(GCM|CCM8?|CBC)-)?(POLY1305|SHA|SHA256|SHA384)$/
    .exec(name);
  if (!found) return undefined;
  const [, exchange, signature, cipher, mode, mac] = found;
  const kex = exchange ? `${exchange}_${signature}` : 'RSA';
  if (cipher === 'CHACHA20') {
    return `TLS_${kex}_WITH_CHACHA20_POLY1305_SHA256`;
  }
  const algorithm = cipher.replace(/(\d+)$/, '_$1');
  const digest = mac === 'SHA' ? 'SHA' : mac;
  return `TLS_${kex}_WITH_${algorithm}_${mode ?? 'CBC'}_${digest}`;
}

module.exports = { chainObject, standardName, toObject };
