// The first JS a runtime runs (runtime.py `_bootstrap`), called with two
// host functions: compileBuiltin(name) gives the wrapper function of
// lib/NAME.js, or undefined, and internalBinding(name) the Python binding NAME.
// It returns the runtime's internal object.
//
// Built-in modules are CommonJS bodies with the parameters
// (exports, require, module, internalBinding); their `require` is
// requireBuiltin, which takes `node:` names and internal ones. Everything
// here is loaded on first use.
'use strict';

// Null-prototype objects, not Map and Set: a program may replace their
// methods, and every built-in not loaded yet goes through here.
const cache = Object.create(null);

// Every built-in module name of Node 26.15.0 (`module.builtinModules`
// without the `_` ones, and the `node:`-only ones without their prefix).
// A name listed here that has no file in lib/ is known but not written yet.
const builtinModules = [
  'assert', 'assert/strict', 'async_hooks', 'buffer', 'child_process',
  'cluster', 'console', 'constants', 'crypto', 'dgram',
  'diagnostics_channel', 'dns', 'dns/promises', 'domain', 'events', 'fs',
  'fs/promises', 'http', 'http2', 'https', 'inspector',
  'inspector/promises', 'module', 'net', 'os', 'path', 'path/posix',
  'path/win32', 'perf_hooks', 'process', 'punycode', 'querystring',
  'readline', 'readline/promises', 'repl', 'stream', 'stream/consumers',
  'stream/promises', 'stream/web', 'string_decoder', 'sys', 'timers',
  'timers/promises', 'tls', 'trace_events', 'tty', 'url', 'util',
  'util/types', 'v8', 'vm', 'wasi', 'worker_threads', 'zlib',
];
// Names that exist only with the `node:` prefix.
const prefixOnly = ['ffi', 'sea', 'sqlite', 'test', 'test/reporters'];
const known = Object.create(null);
for (const name of builtinModules) known[name] = true;
const knownPrefixed = Object.create(null);
for (const name of prefixOnly) knownPrefixed[name] = true;

// The public name of a built-in for `id` as a program writes it, or null
// when `id` is no built-in name (then the CommonJS loader looks for a
// file). `node:x` for an unknown x is still a built-in name, and fails.
function builtinName(id) {
  if (typeof id !== 'string') return null;
  if (id.startsWith('node:')) return id.slice(5);
  return known[id] === true ? id : null;
}

function isBuiltin(id) {
  const name = builtinName(id);
  return name !== null && (known[name] === true || knownPrefixed[name] === true);
}

function notSupported(name) {
  const errors = requireBuiltin('internal/errors');
  return new errors.codes.ERR_NOT_SUPPORTED_YET(`node:${name}`);
}

// require() of a built-in, by public name (`fs`, `node:fs`) or internal
// name (`internal/errors`, which programs cannot reach).
function requireBuiltin(id) {
  const name = id.startsWith('node:') ? id.slice(5) : id;
  const cached = cache[name];
  if (cached !== undefined) return cached.exports;
  const wrapper = compileBuiltin(name);
  if (wrapper == null) {
    if (known[name] === true || knownPrefixed[name] === true) throw notSupported(name);
    const errors = requireBuiltin('internal/errors');
    throw new errors.codes.ERR_UNKNOWN_BUILTIN_MODULE(id);
  }
  const module = { id: name, exports: {}, loaded: false };
  cache[name] = module;
  try {
    wrapper.call(module.exports, module.exports, requireBuiltin, module,
                 internalBinding);
  } catch (error) {
    delete cache[name];
    throw error;
  }
  module.loaded = true;
  return module.exports;
}

// Globals, defined as Node defines them (writable, configurable, not
// enumerable) and loaded on first read: [global name, built-in, export or
// null for the whole module]. Each step adds its own lines in its own
// section; never reorder another step's.
const lazyGlobals = [
  // js-node-runtime: console, process, timers, queueMicrotask.
  ['console', 'console', null],
  ['process', 'process', null],
  ['setTimeout', 'timers', 'setTimeout'],
  ['setInterval', 'timers', 'setInterval'],
  ['setImmediate', 'timers', 'setImmediate'],
  ['clearTimeout', 'timers', 'clearTimeout'],
  ['clearInterval', 'timers', 'clearInterval'],
  ['clearImmediate', 'timers', 'clearImmediate'],
  ['queueMicrotask', 'internal/process/microtask', null],
  // js-node-lib: Buffer.
  ['Buffer', 'buffer', 'Buffer'],
  ['atob', 'buffer', 'atob'],
  ['btoa', 'buffer', 'btoa'],
  // js-node-repl: TextEncoder, TextDecoder.
  ['TextEncoder', 'internal/encoding', 'TextEncoder'],
  ['TextDecoder', 'internal/encoding', 'TextDecoder'],
  // js-node-crypto.
  ['crypto', 'internal/crypto/webcrypto', 'crypto'],
  // js-node-web.
  ['URL', 'internal/url', 'URL'],
  ['URLSearchParams', 'internal/url', 'URLSearchParams'],
  ['DOMException', 'internal/web/dom_exception', 'DOMException'],
  ['QuotaExceededError', 'internal/web/dom_exception', 'QuotaExceededError'],
  ['Event', 'internal/event_target', 'Event'],
  ['CustomEvent', 'internal/event_target', 'CustomEvent'],
  ['EventTarget', 'internal/event_target', 'EventTarget'],
  ['AbortController', 'internal/abort_controller', 'AbortController'],
  ['AbortSignal', 'internal/abort_controller', 'AbortSignal'],
  ['structuredClone', 'internal/structured_clone', 'structuredClone'],
  // js-node-webstreams.
  ['ReadableStream', 'internal/webstreams/readablestream', 'ReadableStream'],
  ['ReadableStreamDefaultReader', 'internal/webstreams/readablestream',
    'ReadableStreamDefaultReader'],
  ['ReadableStreamBYOBReader', 'internal/webstreams/readablestream',
    'ReadableStreamBYOBReader'],
  ['ReadableStreamBYOBRequest', 'internal/webstreams/readablestream',
    'ReadableStreamBYOBRequest'],
  ['ReadableByteStreamController', 'internal/webstreams/readablestream',
    'ReadableByteStreamController'],
  ['ReadableStreamDefaultController', 'internal/webstreams/readablestream',
    'ReadableStreamDefaultController'],
  ['ByteLengthQueuingStrategy', 'internal/webstreams/queuingstrategies',
    'ByteLengthQueuingStrategy'],
  ['CountQueuingStrategy', 'internal/webstreams/queuingstrategies',
    'CountQueuingStrategy'],
  ['WritableStream', 'internal/webstreams/writablestream',
    'WritableStream'],
  ['WritableStreamDefaultWriter', 'internal/webstreams/writablestream',
    'WritableStreamDefaultWriter'],
  ['WritableStreamDefaultController', 'internal/webstreams/writablestream',
    'WritableStreamDefaultController'],
  ['TransformStream', 'internal/webstreams/transformstream',
    'TransformStream'],
  ['TransformStreamDefaultController', 'internal/webstreams/transformstream',
    'TransformStreamDefaultController'],
  ['TextEncoderStream', 'internal/webstreams/encoding',
    'TextEncoderStream'],
  ['TextDecoderStream', 'internal/webstreams/encoding',
    'TextDecoderStream'],
  // js-node-zlib.
  ['CompressionStream', 'internal/webstreams/compression',
    'CompressionStream'],
  ['DecompressionStream', 'internal/webstreams/compression',
    'DecompressionStream'],
];

for (const [name, builtin, key] of lazyGlobals) {
  Object.defineProperty(globalThis, name, {
    configurable: true,
    enumerable: false,
    get() {
      const exports = requireBuiltin(builtin);
      const value = key === null ? exports : exports[key];
      Object.defineProperty(globalThis, name, {
        configurable: true, enumerable: false, writable: true, value,
      });
      return value;
    },
    set(value) {
      Object.defineProperty(globalThis, name, {
        configurable: true, enumerable: false, writable: true, value,
      });
    },
  });
}

// Node's `global`, a plain alias of globalThis (packages and browser shims
// of `process` read it).
Object.defineProperty(globalThis, 'global', {
  configurable: true, enumerable: true, writable: true, value: globalThis,
});

return { requireBuiltin, builtinName, isBuiltin, builtinModules, prefixOnly };
