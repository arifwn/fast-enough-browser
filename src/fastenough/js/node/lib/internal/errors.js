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
// Node's names that are types (written lowercase in the message); a
// capitalized name is a class ("an instance of Error"), anything else is
// written as it is.
const kTypes = ['string', 'function', 'number', 'object', 'Function',
  'Object', 'boolean', 'bigint', 'symbol'];
const classPattern = /^([A-Z][a-z0-9]*)+$/;

function oneOf(list, single, plural) {
  if (list.length > 2) {
    const last = list[list.length - 1];
    return `${plural} ${list.slice(0, -1).join(', ')}, or ${last}`;
  }
  if (list.length === 2) return `${plural} ${list[0]} or ${list[1]}`;
  return `${single} ${list[0]}`;
}

E('ERR_INVALID_ARG_TYPE', (name, expected, actual) => {
  let message = 'The ';
  if (name.endsWith(' argument')) {
    message += `${name} `;
  } else {
    message += `"${name}" ${name.includes('.') ? 'property' : 'argument'} `;
  }
  message += 'must be ';
  const types = [];
  const instances = [];
  const other = [];
  for (const value of Array.isArray(expected) ? expected : [expected]) {
    if (kTypes.includes(value)) types.push(value.toLowerCase());
    else if (classPattern.test(value)) instances.push(value);
    else other.push(value);
  }
  if (instances.length > 0) {
    const index = types.indexOf('object');
    if (index !== -1) {
      types.splice(index, 1);
      instances.push('Object');
    }
  }
  if (types.length > 0) {
    message += oneOf(types, 'of type', 'one of type');
    if (instances.length > 0 || other.length > 0) message += ' or ';
  }
  if (instances.length > 0) {
    if (instances.length > 2) {
      message += oneOf(instances, '', 'an instance of');
    } else {
      message += `an instance of ${instances[0]}`;
      if (instances.length === 2) message += ` or ${instances[1]}`;
    }
    if (other.length > 0) message += ' or ';
  }
  if (other.length > 0) {
    if (other.length > 1) {
      message += oneOf(other, '', 'one of');
    } else {
      if (other[0].toLowerCase() !== other[0]) message += 'an ';
      message += other[0];
    }
  }
  return `${message}.${describeReceived(actual)}`;
}, TypeError);
E('ERR_INVALID_ARG_VALUE', (name, value, reason = 'is invalid') => {
  const kind = name.includes('.') ? 'property' : 'argument';
  // As Node: the value as `inspect` shows it (loaded only for this message).
  let shown = require('internal/util/inspect').inspect(value);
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

// js-node-repl.
E('ERR_ENCODING_NOT_SUPPORTED', 'The "%s" encoding is not supported', RangeError);
E('ERR_ENCODING_INVALID_ENCODED_DATA',
  'The encoded data was not valid for encoding %s', TypeError);
E('ERR_INVALID_THIS', 'Value of "this" must be of type %s', TypeError);
E('ERR_INVALID_RETURN_VALUE', (input, name, value) =>
  `Expected ${input} to be returned from the "${name}" function but got` +
  `${describeReceived(value).slice(' Received'.length)}.`, TypeError);
E('ERR_AMBIGUOUS_ARGUMENT', 'The "%s" argument is ambiguous. %s', TypeError);

// js-node-esm.
E('ERR_MODULE_NOT_FOUND', '%s');
E('ERR_UNSUPPORTED_DIR_IMPORT', '%s');
E('ERR_UNSUPPORTED_RESOLVE_REQUEST', '%s', TypeError);
E('ERR_IMPORT_ATTRIBUTE_MISSING', '%s', TypeError);
E('ERR_IMPORT_ATTRIBUTE_TYPE_INCOMPATIBLE', '%s', TypeError);
E('ERR_IMPORT_ATTRIBUTE_UNSUPPORTED', '%s', TypeError);
E('ERR_UNKNOWN_FILE_EXTENSION', '%s', TypeError);
E('ERR_UNKNOWN_MODULE_FORMAT', '%s', RangeError);
E('ERR_UNSUPPORTED_ESM_URL_SCHEME', '%s');
E('ERR_INVALID_URL', '%s', TypeError);
E('ERR_EVAL_ESM_CANNOT_PRINT', '%s');

// js-node-interop.
E('ERR_REQUIRE_ASYNC_MODULE', '%s');
E('ERR_REQUIRE_CYCLE_MODULE', '%s');

// js-node-tty-fs.
E('ERR_INVALID_FD', '"fd" must be a positive integer: %s', RangeError);
E('ERR_INVALID_CURSOR_POS', 'Cannot set cursor row without setting its column', TypeError);
E('ERR_TTY_INIT_FAILED', 'TTY initialization failed: %s');

// js-node-crypto.
E('ERR_CRYPTO_HASH_FINALIZED', 'Digest already called');
E('ERR_CRYPTO_INVALID_DIGEST', 'Invalid digest: %s', TypeError);
E('ERR_CRYPTO_INVALID_KEYLEN', 'Invalid key length', RangeError);
E('ERR_CRYPTO_INVALID_SCRYPT_PARAMS',
  (detail) => (detail ? `Invalid scrypt params: ${detail}`
    : 'Invalid scrypt params'), RangeError);
E('ERR_CRYPTO_TIMING_SAFE_EQUAL_LENGTH',
  'Input buffers must have the same byte length', RangeError);
E('ERR_ILLEGAL_CONSTRUCTOR', 'Illegal constructor', TypeError);
E('ERR_INCOMPATIBLE_OPTION_PAIR',
  'Option "%s" cannot be used in combination with option "%s"', TypeError);

// js-node-loop.
E('ERR_CHILD_PROCESS_STDIO_MAXBUFFER', '%s maxBuffer length exceeded', RangeError);
E('ERR_UNKNOWN_SIGNAL', 'Unknown signal: %s', TypeError);

// js-node-streams.
E('ERR_ABORTED', 'The operation was aborted');
E('ERR_METHOD_NOT_IMPLEMENTED', 'The %s method is not implemented');
E('ERR_MISSING_ARGS', (...args) => {
  let msg = 'The ';
  const len = args.length;
  // An array names alternatives: ['a', 'b'] is `"a" or "b"`.
  const wrap = (a) => (Array.isArray(a)
    ? a.map((name) => `"${name}"`).join(' or ')
    : `"${a}"`);
  if (len === 1) {
    msg += `${wrap(args[0])} argument`;
  } else if (len === 2) {
    msg += `${wrap(args[0])} and ${wrap(args[1])} arguments`;
  } else {
    msg += `${args.slice(0, -1).map(wrap).join(', ')}, and ${wrap(args[len - 1])} arguments`;
  }
  return `${msg} must be specified`;
}, TypeError);
E('ERR_MULTIPLE_CALLBACK', 'Callback called multiple times');
E('ERR_STREAM_ALREADY_FINISHED',
  'Cannot call %s after a stream was finished');
E('ERR_STREAM_CANNOT_PIPE', 'Cannot pipe, not readable');
E('ERR_STREAM_DESTROYED', 'Cannot call %s after a stream was destroyed');
E('ERR_STREAM_NULL_VALUES', 'May not write null values to stream', TypeError);
E('ERR_STREAM_PREMATURE_CLOSE', 'Premature close');
E('ERR_STREAM_PUSH_AFTER_EOF', 'stream.push() after EOF');
E('ERR_STREAM_UNSHIFT_AFTER_END_EVENT', 'stream.unshift() after end event');
E('ERR_STREAM_WRAP', 'Stream has StringDecoder set or is in objectMode');
E('ERR_STREAM_WRITE_AFTER_END', 'write after end');

// js-node-web.
E('ERR_INVALID_TUPLE',
  'Each query pair must be an iterable [name, value] tuple', TypeError);
E('ERR_INVALID_URI', 'URI malformed', URIError);
E('ERR_ARG_NOT_ITERABLE', '%s must be iterable', TypeError);
E('ERR_EVENT_RECURSION', 'The event "%s" is already being dispatched');

// js-node-net.
E('ERR_SOCKET_BAD_PORT', (name, port, allowZero = true) =>
  `${name} should be ${allowZero ? '>=' : '>'} 0 and < 65536.` +
  `${describeReceived(port)}.`, RangeError);
E('ERR_INVALID_IP_ADDRESS', 'Invalid IP address: %s', TypeError);
E('ERR_INVALID_ADDRESS_FAMILY', (family, host, port) =>
  `Invalid address family: ${family} ${host}:${port}`, RangeError);
E('ERR_SOCKET_CLOSED', 'Socket is closed');
E('ERR_SOCKET_CLOSED_BEFORE_CONNECTION',
  'Socket closed before the connection was established');
E('ERR_SERVER_ALREADY_LISTEN',
  'Listen method has been called more than once without closing.');
E('ERR_SERVER_NOT_RUNNING', 'Server is not running.');

// js-node-webstreams.
E('ERR_INVALID_STATE', 'Invalid state: %s', TypeError);
E('ERR_MISSING_OPTION', '%s is required', TypeError);
// Node also throws this one as a RangeError.
codes.ERR_INVALID_ARG_VALUE.RangeError = makeNodeErrorWithCode(
  RangeError, 'ERR_INVALID_ARG_VALUE',
  (name, shown) =>
    `The ${name.includes('.') ? 'property' : 'argument'} '${name}' is invalid. ` +
    `Received ${shown}`);

// js-node-pipes.
E('ERR_INVALID_SYNC_FORK_INPUT',
  'Asynchronous forks do not support Buffer, TypedArray, DataView or string input: %s',
  TypeError);
E('ERR_IPC_ONE_PIPE', 'Child process can have only one IPC pipe');
E('ERR_IPC_CHANNEL_CLOSED', 'Channel closed');
E('ERR_IPC_DISCONNECTED', 'IPC channel is already disconnected');
E('ERR_CHILD_PROCESS_IPC_REQUIRED',
  "Forked processes must have an IPC channel, missing value 'ipc' in %s");
E('ERR_INVALID_HANDLE_TYPE', 'This handle type cannot be sent', TypeError);

// js-node-http.
E('ERR_HTTP_BODY_NOT_ALLOWED',
  'Adding content for this request method or response status is not allowed.');
E('ERR_HTTP_CONTENT_LENGTH_MISMATCH',
  "Response body's content-length of %s byte(s) does not match the " +
  'content-length of %s byte(s) set in header');
E('ERR_HTTP_HEADERS_SENT',
  'Cannot %s headers after they are sent to the client');
E('ERR_HTTP_INVALID_HEADER_VALUE', 'Invalid value "%s" for header "%s"',
  TypeError);
E('ERR_HTTP_INVALID_STATUS_CODE', 'Invalid status code: %s', RangeError);
E('ERR_HTTP_REQUEST_TIMEOUT', 'Request timeout');
E('ERR_HTTP_SOCKET_ASSIGNED', 'ServerResponse has an already assigned socket');
E('ERR_HTTP_SOCKET_ENCODING',
  'Changing the socket encoding is not allowed per RFC7230 Section 3.');
E('ERR_HTTP_TRAILER_INVALID',
  'Trailers are invalid with this transfer encoding');
E('ERR_INVALID_CHAR', (name, field) => (field === undefined
  ? `Invalid character in ${name}`
  : `Invalid character in ${name} ["${field}"]`), TypeError);
E('ERR_INVALID_HTTP_TOKEN', '%s must be a valid HTTP token ["%s"]', TypeError);
E('ERR_INVALID_PROTOCOL', 'Protocol "%s" not supported. Expected "%s"',
  TypeError);
E('ERR_UNESCAPED_CHARACTERS', '%s contains unescaped characters', TypeError);

// js-node-zlib.
E('ERR_BUFFER_TOO_LARGE', 'Cannot create a Buffer larger than %s bytes', RangeError);
E('ERR_TRAILING_JUNK_AFTER_STREAM_END',
  'Trailing junk found after the end of the compressed stream', TypeError);
E('ERR_ZSTD_INVALID_PARAM', '%s is not a valid zstd parameter', RangeError);
E('ERR_USE_AFTER_CLOSE', '%s was closed');

// js-node-tls.
E('ERR_TLS_CERT_ALTNAME_INVALID',
  "Hostname/IP does not match certificate's altnames: %s");
E('ERR_TLS_INVALID_PROTOCOL_VERSION',
  '"%s" is not a valid %s TLS protocol version', TypeError);
E('ERR_TLS_PROTOCOL_VERSION_CONFLICT',
  'TLS protocol version "%s" conflicts with secureProtocol "%s"', TypeError);
E('ERR_TLS_INVALID_PROTOCOL_METHOD', '%s', TypeError);
E('ERR_TLS_HANDSHAKE_TIMEOUT', 'TLS handshake timeout');
E('ERR_TLS_REQUIRED_SERVER_NAME',
  '"servername" is required parameter for Server.addContext');
E('ERR_TLS_RENEGOTIATION_DISABLED',
  'TLS session renegotiation disabled for this socket');
E('ERR_TLS_SNI_FROM_SERVER',
  'Cannot issue SNI from a TLS server-side socket');
E('ERR_TLS_ALPN_CALLBACK_WITH_PROTOCOLS',
  'The ALPNCallback and ALPNProtocols TLS options are mutually exclusive',
  TypeError);
E('ERR_TLS_ALPN_CALLBACK_INVALID_RESULT', (value, protocols) =>
  `ALPN callback returned a value (${value}) that did not match any of the ` +
  `client's offered protocols (${protocols.join(', ')})`, TypeError);

module.exports = { codes, E, describeReceived };
