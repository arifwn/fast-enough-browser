// What `dns` and `dns/promises` share: the checks, the order of results and
// the lookups themselves.
'use strict';

const { codes } = require('internal/errors');
const { nextTick } = require('process');
const { isIP } = require('internal/net/ip');
const {
  validateBoolean, validateFunction, validateNumber, validatePort,
  validateString,
} = require('internal/net/validate');
const binding = internalBinding('dns');

const { Error, JSON } = globalThis;
const { parse } = JSON;
const { ADDRCONFIG, V4MAPPED, ALL } = binding.constants;

const orders = ['verbatim', 'ipv4first', 'ipv6first'];
let defaultOrder = 'verbatim';

function validateOneOf(value, name, allowed) {
  if (!allowed.includes(value)) {
    const list = allowed
      .map((one) => (typeof one === 'string' ? `'${one}'` : String(one)))
      .join(', ');
    throw new codes.ERR_INVALID_ARG_VALUE(name, value, `must be one of: ${list}`);
  }
}

function dnsException(status, code, syscall, hostname) {
  const error = new Error(
    `${syscall} ${code}${hostname ? ` ${hostname}` : ''}`);
  error.errno = status;
  error.code = code;
  error.syscall = syscall;
  if (hostname) error.hostname = hostname;
  return error;
}

// The options of `lookup`, checked. `options` may be a family.
function lookupOptions(hostname, options) {
  const result = { hints: 0, family: 0, all: false, order: defaultOrder };
  if (typeof options === 'number') {
    validateOneOf(options, 'family', [0, 4, 6]);
    result.family = options;
  } else if (options !== undefined && typeof options !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE('options', ['integer', 'object'],
                                         options);
  } else if (options !== undefined && options !== null) {
    const { hints, family, all, verbatim, order } = options;
    if (hints != null) {
      validateNumber(hints, 'options.hints');
      result.hints = hints >>> 0;
      if ((result.hints & ~(ADDRCONFIG | ALL | V4MAPPED)) !== 0) {
        throw new codes.ERR_INVALID_ARG_VALUE('hints', result.hints);
      }
    }
    if (family != null) {
      if (family === 'IPv4') {
        result.family = 4;
      } else if (family === 'IPv6') {
        result.family = 6;
      } else {
        validateOneOf(family, 'options.family', [0, 4, 6]);
        result.family = family;
      }
    }
    if (all != null) {
      validateBoolean(all, 'options.all');
      result.all = all;
    }
    if (verbatim != null) {
      validateBoolean(verbatim, 'options.verbatim');
      result.order = verbatim ? 'verbatim' : 'ipv4first';
    }
    if (order != null) {
      validateOneOf(order, 'options.order', orders);
      result.order = order;
    }
  }
  if (!hostname) {
    throw new codes.ERR_INVALID_ARG_VALUE('hostname', hostname,
                                          'must be a non-empty string');
  }
  return result;
}

function sortByOrder(addresses, order) {
  if (order === 'verbatim') return addresses;
  const first = order === 'ipv4first' ? 4 : 6;
  return [
    ...addresses.filter((entry) => entry.family === first),
    ...addresses.filter((entry) => entry.family !== first),
  ];
}

// `done(error)` or `done(null, addresses)`, never before this returns.
function resolveName(hostname, { hints, family, order }, done) {
  const literal = isIP(hostname);
  if (literal) {
    nextTick(done, null, [{ address: hostname, family: literal }]);
    return;
  }
  binding.lookup(hostname, family, hints, (status, code, json) => {
    if (status !== 0) {
      done(dnsException(status, code, 'getaddrinfo', hostname));
      return;
    }
    const addresses = parse(json).map(
      (entry) => ({ address: entry[0], family: entry[1] }));
    done(null, sortByOrder(addresses, order));
  });
}

function lookup(hostname, options, callback) {
  if (hostname) validateString(hostname, 'hostname');
  if (typeof options === 'function') {
    callback = options;
    options = undefined;
  } else {
    validateFunction(callback, 'callback');
  }
  const checked = lookupOptions(hostname, options);
  resolveName(hostname, checked, (error, addresses) => {
    if (error) {
      callback(error);
    } else if (checked.all) {
      callback(null, addresses);
    } else {
      callback(null, addresses[0].address, addresses[0].family);
    }
  });
}

function lookupPromise(hostname, options) {
  if (hostname) validateString(hostname, 'hostname');
  const checked = lookupOptions(hostname, options);
  return new Promise((resolve, reject) => {
    resolveName(hostname, checked, (error, addresses) => {
      if (error) reject(error);
      else resolve(checked.all ? addresses : addresses[0]);
    });
  });
}

function checkService(address, port) {
  if (isIP(address) === 0) {
    throw new codes.ERR_INVALID_ARG_VALUE('address', address);
  }
  validatePort(port);
}

function resolveService(address, port, done) {
  binding.lookupService(address, +port, (status, code, host, service) => {
    if (status !== 0) {
      done(dnsException(status, code, 'getnameinfo', address));
    } else {
      done(null, host, service);
    }
  });
}

function lookupService(address, port, callback) {
  if (arguments.length !== 3) {
    throw new codes.ERR_MISSING_ARGS('address', 'port', 'callback');
  }
  checkService(address, port);
  validateFunction(callback, 'callback');
  resolveService(address, port, callback);
}

function lookupServicePromise(address, port) {
  if (arguments.length !== 2) {
    throw new codes.ERR_MISSING_ARGS('address', 'port');
  }
  checkService(address, port);
  return new Promise((resolve, reject) => {
    resolveService(address, port, (error, hostname, service) => {
      if (error) reject(error);
      else resolve({ hostname, service });
    });
  });
}

function getDefaultResultOrder() {
  return defaultOrder;
}

function setDefaultResultOrder(order) {
  validateOneOf(order, 'dnsOrder', orders);
  defaultOrder = order;
}

// The names of c-ares' failures, which programs compare `code` with.
const errorCodes = {
  NODATA: 'ENODATA', FORMERR: 'EFORMERR', SERVFAIL: 'ESERVFAIL',
  NOTFOUND: 'ENOTFOUND', NOTIMP: 'ENOTIMP', REFUSED: 'EREFUSED',
  BADQUERY: 'EBADQUERY', BADNAME: 'EBADNAME', BADFAMILY: 'EBADFAMILY',
  BADRESP: 'EBADRESP', CONNREFUSED: 'ECONNREFUSED', TIMEOUT: 'ETIMEOUT',
  EOF: 'EOF', FILE: 'EFILE', NOMEM: 'ENOMEM', DESTRUCTION: 'EDESTRUCTION',
  BADSTR: 'EBADSTR', BADFLAGS: 'EBADFLAGS', NONAME: 'ENONAME',
  BADHINTS: 'EBADHINTS', NOTINITIALIZED: 'ENOTINITIALIZED',
  LOADIPHLPAPI: 'ELOADIPHLPAPI',
  ADDRGETNETWORKPARAMS: 'EADDRGETNETWORKPARAMS', CANCELLED: 'ECANCELLED',
};

// Everything that needs a DNS client of our own, which there is none yet.
const unsupported = [
  'resolve', 'resolve4', 'resolve6', 'resolveAny', 'resolveCaa',
  'resolveCname', 'resolveMx', 'resolveNaptr', 'resolveNs', 'resolvePtr',
  'resolveSoa', 'resolveSrv', 'resolveTlsa', 'resolveTxt', 'reverse',
];

function refuser(name) {
  return () => {
    throw new codes.ERR_NOT_SUPPORTED_YET(name);
  };
}

// Adds what both modules refuse; `prefix` is `dns.` or `dns.promises.`.
function addUnsupported(exports, prefix) {
  for (const name of [...unsupported, 'getServers', 'setServers']) {
    exports[name] = refuser(`${prefix}${name}`);
  }
  const Resolver = refuser(`${prefix}Resolver`);
  exports.Resolver = function() { Resolver(); };
}

module.exports = {
  ADDRCONFIG, ALL, V4MAPPED, addUnsupported, errorCodes,
  getDefaultResultOrder, lookup, lookupPromise, lookupService,
  lookupServicePromise, setDefaultResultOrder,
};
