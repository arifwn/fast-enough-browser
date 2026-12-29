// WHATWG DOMException (`internal/web/dom_exception`).
'use strict';

const { codes } = require('internal/errors');

const { defineProperty: ObjectDefineProperty } = Object;
const { captureStackTrace } = Error;
const SymbolToStringTag = Symbol.toStringTag;
const WeakMapCtor = WeakMap;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const weakMapGet = uncurry(WeakMapCtor.prototype.get);
const weakMapSet = uncurry(WeakMapCtor.prototype.set);

const stateMap = new WeakMapCtor();

const LEGACY_NAME_TO_CODE = {
  IndexSizeError: 1,
  HierarchyRequestError: 3,
  WrongDocumentError: 4,
  InvalidCharacterError: 5,
  NoModificationAllowedError: 7,
  NotFoundError: 8,
  NotSupportedError: 9,
  InUseAttributeError: 10,
  InvalidStateError: 11,
  SyntaxError: 12,
  InvalidModificationError: 13,
  NamespaceError: 14,
  InvalidAccessError: 15,
  TypeMismatchError: 17,
  SecurityError: 18,
  NetworkError: 19,
  AbortError: 20,
  URLMismatchError: 21,
  QuotaExceededError: 22,
  TimeoutError: 23,
  InvalidNodeTypeError: 24,
  DataCloneError: 25,
};

const LEGACY_CODE_CONSTANTS = [
  ['INDEX_SIZE_ERR', 1],
  ['DOMSTRING_SIZE_ERR', 2],
  ['HIERARCHY_REQUEST_ERR', 3],
  ['WRONG_DOCUMENT_ERR', 4],
  ['INVALID_CHARACTER_ERR', 5],
  ['NO_DATA_ALLOWED_ERR', 6],
  ['NO_MODIFICATION_ALLOWED_ERR', 7],
  ['NOT_FOUND_ERR', 8],
  ['NOT_SUPPORTED_ERR', 9],
  ['INUSE_ATTRIBUTE_ERR', 10],
  ['INVALID_STATE_ERR', 11],
  ['SYNTAX_ERR', 12],
  ['INVALID_MODIFICATION_ERR', 13],
  ['NAMESPACE_ERR', 14],
  ['INVALID_ACCESS_ERR', 15],
  ['VALIDATION_ERR', 16],
  ['TYPE_MISMATCH_ERR', 17],
  ['SECURITY_ERR', 18],
  ['NETWORK_ERR', 19],
  ['ABORT_ERR', 20],
  ['URL_MISMATCH_ERR', 21],
  ['QUOTA_EXCEEDED_ERR', 22],
  ['TIMEOUT_ERR', 23],
  ['INVALID_NODE_TYPE_ERR', 24],
  ['DATA_CLONE_ERR', 25],
];

function checkDOMException(self) {
  const state = (self !== null && typeof self === 'object')
    ? weakMapGet(stateMap, self)
    : undefined;
  if (state === undefined) {
    throw new codes.ERR_INVALID_THIS('DOMException');
  }
  return state;
}

class DOMException extends Error {
  constructor(message = '', name = 'Error') {
    const msg = `${message}`;
    const errName = `${name}`;
    super(msg);
    weakMapSet(stateMap, this, { name: errName, message: msg });
    captureStackTrace(this, DOMException);
  }

  get name() {
    return checkDOMException(this).name;
  }

  get message() {
    return checkDOMException(this).message;
  }

  get code() {
    return LEGACY_NAME_TO_CODE[checkDOMException(this).name] ?? 0;
  }
}

ObjectDefineProperty(DOMException.prototype, SymbolToStringTag, {
  value: 'DOMException',
  configurable: true,
});

for (const prop of ['name', 'message', 'code']) {
  ObjectDefineProperty(DOMException.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

for (let i = 0; i < LEGACY_CODE_CONSTANTS.length; i++) {
  const [constName, codeVal] = LEGACY_CODE_CONSTANTS[i];
  const desc = { value: codeVal, enumerable: true, writable: false, configurable: false };
  ObjectDefineProperty(DOMException, constName, desc);
  ObjectDefineProperty(DOMException.prototype, constName, desc);
}

// WebIDL's QuotaExceededError, which Node 26 has as a global: a
// DOMException named QuotaExceededError with `quota` and `requested`
// (null unless given).
const quotaMap = new WeakMapCtor();
const RangeErrorCtor = RangeError;
const TypeErrorCtor = TypeError;
const NumberIsFinite = Number.isFinite;

// A `quota` or `requested` option: null when absent, else a finite,
// non-negative double (WebIDL's `double`).
function quotaOption(options, key) {
  if (options == null) return null;
  const raw = options[key];
  if (raw === undefined) return null;
  const value = +raw;
  if (!NumberIsFinite(value)) {
    throw new TypeErrorCtor(`Cannot convert options.${key} to a double: the value is ${value}`);
  }
  if (value < 0) {
    throw new RangeErrorCtor(`options.${key} must not be negative`);
  }
  return value;
}

class QuotaExceededError extends DOMException {
  constructor(message = '', options = undefined) {
    super(message, 'QuotaExceededError');
    const quota = quotaOption(options, 'quota');
    const requested = quotaOption(options, 'requested');
    if (quota !== null && requested !== null && requested < quota) {
      throw new RangeErrorCtor('options.requested must not be less than options.quota');
    }
    weakMapSet(quotaMap, this, { quota, requested });
    captureStackTrace(this, QuotaExceededError);
  }

  get quota() {
    const state = weakMapGet(quotaMap, this);
    if (state === undefined) throw new codes.ERR_INVALID_THIS('QuotaExceededError');
    return state.quota;
  }

  get requested() {
    const state = weakMapGet(quotaMap, this);
    if (state === undefined) throw new codes.ERR_INVALID_THIS('QuotaExceededError');
    return state.requested;
  }
}

ObjectDefineProperty(QuotaExceededError.prototype, SymbolToStringTag, {
  value: 'QuotaExceededError',
  configurable: true,
});

for (const prop of ['quota', 'requested']) {
  ObjectDefineProperty(QuotaExceededError.prototype, prop, {
    enumerable: true,
    configurable: true,
  });
}

module.exports = { DOMException, QuotaExceededError };
