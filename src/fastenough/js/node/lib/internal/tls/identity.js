// `tls.checkServerIdentity` (`internal/tls/identity`): whether a certificate
// is for the name we asked for (RFC 6125 as Node applies it).
'use strict';

const { codes } = require('internal/errors');
const { isIP, isIPv4 } = require('internal/net/ip');

const { Array, JSON, Number, RegExp, String } = globalThis;
const { isArray } = Array;
const { parse } = JSON;

// `DNS:a, IP Address:b` as [type, value] pairs. A quoted value is a JSON
// string, so that a name holding ", DNS:x" stays one name.
function altNames(text) {
  const entry = /(?:^|, )([^:,]*):("(?:[^"\\]|\\.)*"|[^,]*)/y;
  const found = [];
  let match;
  while ((match = entry.exec(text)) !== null) {
    let value = match[2];
    if (value[0] === '"') {
      try {
        value = parse(value);
      } catch {
        break;
      }
    }
    found.push([match[1], value]);
  }
  return found;
}

// An address in one spelling: IPv6 as eight numbers.
function canonicalIP(address) {
  if (isIPv4(address)) return address;
  if (!isIP(address)) return null;
  let text = address.split('%')[0];
  const dotted = /(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(text);
  if (dotted) {
    const [, a, b, c, d] = dotted;
    text = text.slice(0, dotted.index) +
      `${(Number(a) << 8 | Number(b)).toString(16)}:` +
      `${(Number(c) << 8 | Number(d)).toString(16)}`;
  }
  const [head, tail] = text.split('::');
  const left = head ? head.split(':') : [];
  const right = tail ? tail.split(':') : [];
  const groups = tail === undefined ? left : [
    ...left, ...Array(8 - left.length - right.length).fill('0'), ...right];
  return groups.map((group) => Number(`0x${group}`).toString(16)).join(':');
}

function unfqdn(host) {
  return host.replace(/[.]$/, '');
}

function labels(host) {
  return unfqdn(host)
    .replace(/[A-Z]/g, (letter) => letter.toLowerCase())
    .split('.');
}

// Whether the name `pattern` of a certificate covers the labels `host`.
function matches(host, pattern) {
  if (!pattern) return false;
  const parts = labels(String(pattern));
  if (parts.length !== host.length) return false;
  // Empty labels and characters outside printable ASCII match nothing.
  if (parts.some((part) => part === '' || /[^\x21-\x7f]/.test(part))) {
    return false;
  }
  for (let i = parts.length - 1; i > 0; i--) {
    if (parts[i] !== host[i]) return false;
  }
  const [name] = host;
  const [wanted] = parts;
  const pieces = wanted.split('*');
  if (pieces.length === 1) return name === wanted;
  // One `*`, in the leftmost of at least three labels, and none for an
  // internationalized label.
  if (pieces.length > 2 || parts.length <= 2 || wanted.includes('xn--')) {
    return false;
  }
  const [prefix, suffix] = pieces;
  return prefix.length + suffix.length <= name.length &&
    name.startsWith(prefix) && name.endsWith(suffix);
}

function checkServerIdentity(hostname, cert) {
  const subject = cert.subject;
  const alternatives = cert.subjectaltname;
  const names = [];
  const addresses = [];
  hostname = `${hostname}`;
  if (alternatives) {
    for (const [type, value] of altNames(alternatives)) {
      if (type === 'DNS') names.push(value);
      else if (type === 'IP Address') addresses.push(canonicalIP(value) ?? value);
    }
  }
  let reason = null;
  const host = unfqdn(hostname);
  if (isIP(host)) {
    if (!addresses.includes(canonicalIP(host))) {
      reason = `IP: ${host} is not in the cert's list: ${addresses.join(', ')}`;
    }
  } else if (names.length > 0 || subject?.CN) {
    const wanted = labels(host);
    if (names.length > 0) {
      if (!names.some((name) => matches(wanted, name))) {
        reason = `Host: ${host}. is not in the cert's altnames: ${alternatives}`;
      }
    } else {
      const common = subject.CN;
      const found = isArray(common)
        ? common.some((name) => matches(wanted, name))
        : matches(wanted, common);
      if (!found) reason = `Host: ${host}. is not cert's CN: ${common}`;
    }
  } else {
    reason = 'Cert does not contain a DNS name';
  }
  if (reason === null) return undefined;
  const error = new codes.ERR_TLS_CERT_ALTNAME_INVALID(reason);
  error.reason = reason;
  error.host = hostname;
  error.cert = cert;
  return error;
}

module.exports = { checkServerIdentity };
