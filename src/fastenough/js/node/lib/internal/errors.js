// Node's errors with a `code` (`internal/errors`).
//
// `codes.ERR_X` is a class per code and base (`new codes.ERR_X(...args)`),
// whose message comes from the table entry: a string with %s for the
// arguments, or a function of them. As Node's, an instance is a plain
// `TypeError` (or `Error`, `RangeError`) to a program: its constructor is
// named after the base, `code` is its one enumerable own property, and
// `String(error)` is `TypeError [ERR_X]: message`.
//
// Add a code with E(code, message, Base) below, in your step's section;
// keep the sections apart so that steps merge cleanly.
'use strict';

const codes = {};

function format(message, args) {
  if (typeof message === 'function') return message(...args);
  let index = 0;
  return message.replace(/%[sdi]/g, () => String(args[index++]));
}

function makeNodeErrorWithCode(Base, key, message) {
  // A computed name keeps `constructor.name` the base's, as Node's does.
  const holder = {
    [Base.name]: class extends Base {
      constructor(...args) {
        super(format(message, args));
        Object.defineProperty(this, 'code', {
          value: key, enumerable: true, writable: true, configurable: true,
        });
      }

      toString() {
        return `${this.name} [${key}]: ${this.message}`;
      }
    },
  };
  return holder[Base.name];
}

function E(key, message, Base = Error) {
  codes[key] = makeNodeErrorWithCode(Base, key, message);
}

// What a value looks like at the end of an ERR_INVALID_ARG_TYPE message
// ("Received type number (1)"), as Node writes it for primitives.
function describeReceived(value) {
  if (value == null) return ` Received ${value}`;
  if (typeof value === 'function') {
    return ` Received function ${value.name}`;
  }
  if (typeof value === 'object') {
    if (value.constructor && value.constructor.name) {
      return ` Received an instance of ${value.constructor.name}`;
    }
    return ' Received [object Object]';
  }
  let shown = typeof value === 'string' ? `'${value}'` : String(value);
  if (typeof value === 'bigint') shown += 'n';
  if (shown.length > 28) shown = `${shown.slice(0, 25)}...`;
  return ` Received type ${typeof value} (${shown})`;
}

// Base (js-node-base).
E('ERR_INVALID_ARG_TYPE', (name, expected, actual) => {
  const kind = name.includes('.') ? 'property' : 'argument';
  const list = Array.isArray(expected) ? expected : [expected];
  const types = list.length > 1
    ? `one of type ${list.slice(0, -1).join(', ')} or ${list[list.length - 1]}`
    : `of type ${list[0]}`;
  return `The "${name}" ${kind} must be ${types}.${describeReceived(actual)}`;
}, TypeError);
E('ERR_INVALID_ARG_VALUE', (name, value, reason = 'is invalid') => {
  const kind = name.includes('.') ? 'property' : 'argument';
  let shown = typeof value === 'string' ? `'${value}'` : String(value);
  if (shown.length > 128) shown = `${shown.slice(0, 128)}...`;
  return `The ${kind} '${name}' ${reason}. Received ${shown}`;
}, TypeError);
E('ERR_OUT_OF_RANGE', (name, range, received) =>
  `The value of "${name}" is out of range. It must be ${range}. ` +
  `Received ${String(received)}`, RangeError);
E('ERR_UNKNOWN_BUILTIN_MODULE', 'No such built-in module: %s');
// Not Node's: a built-in module that Node has and js.node does not yet.
E('ERR_NOT_SUPPORTED_YET',
  (name) => `${name} is not supported yet by fastenough.js`);

// js-node-modules.
E('ERR_INVALID_MODULE_SPECIFIER', '%s', TypeError);
E('ERR_INVALID_PACKAGE_CONFIG', '%s');
E('ERR_INVALID_PACKAGE_TARGET', '%s');
E('ERR_PACKAGE_IMPORT_NOT_DEFINED', '%s', TypeError);
E('ERR_PACKAGE_PATH_NOT_EXPORTED', '%s');

// js-node-runtime.
E('ERR_CONSOLE_WRITABLE_STREAM',
  'Console expects a writable stream instance for %s', TypeError);

// js-node-lib.
E('ERR_UNHANDLED_ERROR', (err = undefined) => {
  let text;
  if (err === undefined) text = 'undefined';
  else if (err === null) text = 'null';
  else if (typeof err === 'string') text = `'${err}'`;
  else if (typeof err === 'bigint') text = `${String(err)}n`;
  else if (typeof err === 'object') {
    try {
      const util = require('util');
      text = util.inspect(err);
    } catch {
      text = String(err);
    }
  } else {
    text = String(err);
  }
  return `Unhandled error. (${text})`;
});
E('ERR_BUFFER_OUT_OF_BOUNDS', (name) => {
  if (name) return `"${name}" is outside of buffer bounds`;
  return 'Attempt to access memory outside buffer bounds';
}, RangeError);
E('ERR_UNKNOWN_ENCODING', 'Unknown encoding: %s', TypeError);
E('ERR_INVALID_BUFFER_SIZE', 'Buffer size must be a multiple of %s', RangeError);
E('ERR_INVALID_URL_SCHEME', 'The URL must be of scheme %s', TypeError);
E('ERR_INVALID_FILE_URL_HOST', 'File URL host must be "localhost" or empty on %s', TypeError);
E('ERR_INVALID_FILE_URL_PATH', 'File URL path %s', TypeError);
E('ERR_FS_EISDIR', (syscall, path) =>
  `Path is a directory: ${syscall} returned EISDIR (is a directory) ${path}`
);

module.exports = { codes, E, describeReceived };
