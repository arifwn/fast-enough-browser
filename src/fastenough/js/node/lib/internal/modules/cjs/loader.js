// The CommonJS loader: `Module`, `require` and the module cache, shaped as
// Node's `internal/modules/cjs/loader`. What JS cannot do (resolve, read,
// compile) is the `modules` binding (bindings/modules.py). It is all JS, so
// that a `require` inside a module nests only in the program.
'use strict';

const binding = internalBinding('modules');
const { requireBuiltin, builtinName, isBuiltin, builtinModules, prefixOnly } =
  binding.internal;
const { codes } = require('internal/errors');

// Taken now: the program may replace any of these later.
const ReflectApply = Reflect.apply;
const ObjectCreate = Object.create;
const ObjectDefineProperty = Object.defineProperty;
const ObjectKeys = Object.keys;
const ObjectHasOwn = Object.hasOwn;
const ArrayIsArray = Array.isArray;
const JSONParse = JSON.parse;
const DecodeURIComponent = decodeURIComponent;
const SafeError = Error;
const { push, splice, indexOf, join, slice: arraySlice } = Array.prototype;
const { startsWith, endsWith, slice, split, lastIndexOf } = String.prototype;
const StringIndexOf = String.prototype.indexOf;
const { get: parentOf, set: setParent } = WeakMap.prototype;
const { add: addTo, has: isIn, delete: deleteFrom } = WeakSet.prototype;
const call = (fn, self, ...args) => ReflectApply(fn, self, args);

const parents = new WeakMap();
// The modules that are ES modules.
const esModules = new WeakSet();
// The modules whose wrapper is running.
const executing = new WeakSet();
// The main module, once the program has one.
let mainModule;

const wrapper = [
  '(function (exports, require, module, __filename, __dirname) { ',
  '\n});',
];

function validateString(value, name) {
  if (typeof value !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'string', value);
  }
}

function Module(id = '', parent) {
  this.id = id;
  this.path = binding.dirname(id);
  this.exports = {};
  this.filename = null;
  this.loaded = false;
  this.children = [];
  this.paths = [];
  call(setParent, parents, this, parent);
  addChild(parent, this);
}

function addChild(parent, child) {
  const children = parent && parent.children;
  if (ArrayIsArray(children) && call(indexOf, children, child) === -1) {
    call(push, children, child);
  }
}

function removeChild(parent, child) {
  const children = parent && parent.children;
  if (ArrayIsArray(children)) {
    const index = call(indexOf, children, child);
    if (index !== -1) call(splice, children, index, 1);
  }
}

ObjectDefineProperty(Module.prototype, 'parent', {
  configurable: true,
  get() { return call(parentOf, parents, this); },
  set(value) { call(setParent, parents, this, value); },
});

Module.Module = Module;
Module._cache = ObjectCreate(null);
Module._extensions = ObjectCreate(null);
Module.globalPaths = [];
Module.wrapper = wrapper;
Module.wrap = (script) => `${wrapper[0]}${script}${wrapper[1]}`;
Module.builtinModules = [...builtinModules];
for (const name of prefixOnly) call(push, Module.builtinModules, `node:${name}`);
Module.isBuiltin = (name) => isBuiltin(name);

Module._nodeModulePaths = (from) => {
  const joined = binding.lookupPaths(from);
  return call(split, joined, '\0');
};

function isRelative(request) {
  return request === '.' || request === '..' ||
    call(startsWith, request, './') || call(startsWith, request, '../');
}

function directoryOf(parent) {
  return parent && parent.filename ? binding.dirname(parent.filename)
    : binding.cwd();
}

Module._resolveLookupPaths = (request, parent) => {
  if (isBuiltin(request)) return null;
  if (isRelative(request)) return [directoryOf(parent)];
  const paths = parent && parent.paths;
  return ArrayIsArray(paths) && paths.length
    ? call(arraySlice, paths, 0)
    : Module._nodeModulePaths(directoryOf(parent));
};

// The files that required `module`, the nearest first, as far as they go.
function requireStack(module) {
  const stack = [];
  for (let at = module; at; at = call(parentOf, parents, at)) {
    call(push, stack, at.filename || at.id);
  }
  return stack;
}

// The error of a failed resolution, made where the parent chain is known.
function resolveError(failure, parent) {
  const { code, props } = failure;
  if (code !== 'MODULE_NOT_FOUND') {
    return new codes[code](failure.message);
  }
  let { message } = failure;
  const stack = requireStack(parent);
  if (failure.stack && stack.length) {
    message += `\nRequire stack:\n- ${call(join, stack, '\n- ')}`;
  }
  const error = new SafeError(message);
  error.code = code;
  if (failure.stack) error.requireStack = stack;
  for (const key of ObjectKeys(props)) error[key] = props[key];
  return error;
}

Module._resolveFilename = function _resolveFilename(
  request, parent, isMain, options) {
  if (isBuiltin(request)) return request;
  validateString(request, 'request');
  let option = 'lookup';
  let list = parent && parent.paths;
  if (options !== undefined && options !== null &&
      options.paths !== undefined) {
    if (!ArrayIsArray(options.paths)) {
      throw new codes.ERR_INVALID_ARG_VALUE('options.paths', options.paths);
    }
    option = 'paths';
    list = options.paths;
  }
  if (!ArrayIsArray(list) || (option === 'lookup' && list.length === 0)) {
    option = '';
    list = [];
  }
  for (let index = 0; index < list.length; index++) {
    validateString(list[index], 'paths');
  }
  const answer = binding.resolve(
    request,
    directoryOf(parent),
    (parent && (parent.filename || parent.id)) || binding.cwd(),
    option,
    call(join, list, '\0'),
    call(join, ObjectKeys(Module._extensions), '\0'));
  if (answer[0] === '{') throw resolveError(JSONParse(answer), parent);
  return call(slice, answer, call(StringIndexOf, answer, '\0') + 1);
};

Module._load = function _load(request, parent, isMain) {
  if (typeof request === 'string' && call(startsWith, request, 'node:')) {
    // Only Node's own names: never an internal built-in.
    if (!isBuiltin(request)) {
      throw new codes.ERR_UNKNOWN_BUILTIN_MODULE(request);
    }
    return requireBuiltin(request);
  }
  if (builtinName(request) !== null) return requireBuiltin(request);
  const filename = Module._resolveFilename(request, parent, isMain);
  // An `imports` entry may name a built-in.
  if (isBuiltin(filename)) return requireBuiltin(filename);
  const cached = Module._cache[filename];
  if (cached !== undefined) {
    if (cached.loaded === false) checkCycle(cached, parent);
    addChild(parent, cached);
    return cached.exports;
  }
  const module = new Module(filename, parent);
  if (isMain) {
    mainModule = module;
    module.id = '.';
  }
  Module._cache[filename] = module;
  // `finally`, not `catch` and `throw`, so that the error keeps its frames.
  let threw = true;
  try {
    module.load(filename);
    threw = false;
  } finally {
    if (threw) {
      delete Module._cache[filename];
      removeChild(parent, module);
    }
  }
  return module.exports;
};

// A `require` of a module that is not finished. CommonJS modules see what it
// has exported so far, an ES module cannot be seen like that.
function checkCycle(module, parent) {
  if (call(isIn, esModules, module)) {
    const from = call(parentOf, parents, module);
    throw new codes.ERR_REQUIRE_CYCLE_MODULE(
      `Cannot require() ES Module ${module.filename} in a cycle.` +
      (from ? ` (from ${from.filename || from.id})` : ''));
  }
  // Without a parent it is an ES module that imports it, on its way.
  if (parent === null) {
    throw new codes.ERR_REQUIRE_CYCLE_MODULE(
      `Cannot import CommonJS Module ${module.filename} in a cycle.`);
  }
}

// `require()` of an ES module: `exports` is its namespace, or its
// "module.exports" export.
function requireESModule(module, filename) {
  call(addTo, esModules, module);
  const namespace = binding.requireModule(filename);
  const parent = call(parentOf, parents, module);
  if (namespace === 'async') {
    const stack = requireStack(parent);
    const error = new codes.ERR_REQUIRE_ASYNC_MODULE(
      'require() cannot be used on an ESM graph with top-level await. Use ' +
      'import() instead. To see where the top-level await comes from, use ' +
      '--experimental-print-required-tla.\n' +
      `Required module: ${filename}` +
      (stack.length ? `\nRequire stack:\n- ${call(join, stack, '\n- ')}` : ''));
    ObjectDefineProperty(error, 'requireStack', {
      configurable: true, writable: true, value: stack,
    });
    throw error;
  }
  if (namespace === 'cycle') {
    const from = parent ? ` (from ${parent.filename || parent.id})` : '';
    throw new codes.ERR_REQUIRE_CYCLE_MODULE(
      `Cannot require() ES Module ${filename} in a cycle.${from} A cycle ` +
      'involving require(esm) is not allowed to maintain invariants ' +
      'mandated by the ECMAScript specification. Try making at least part ' +
      'of the dependency in the graph lazily loaded.');
  }
  module.exports = ObjectHasOwn(namespace, 'module.exports')
    ? namespace['module.exports'] : namespace;
}

function extensionOf(filename) {
  const name = call(slice, filename, call(lastIndexOf, filename, '/') + 1);
  let start = 0;
  let index;
  while ((index = call(StringIndexOf, name, '.', start)) !== -1) {
    start = index + 1;
    if (index === 0) continue;
    const extension = call(slice, name, index);
    if (Module._extensions[extension]) return extension;
  }
  return '.js';
}

Module.prototype.load = function load(filename) {
  this.filename = filename;
  this.paths = Module._nodeModulePaths(binding.dirname(filename));
  Module._extensions[extensionOf(filename)](this, filename);
  this.loaded = true;
};

Module.prototype.require = function require(id) {
  validateString(id, 'id');
  if (id === '') {
    throw new codes.ERR_INVALID_ARG_VALUE('id', id,
                                          'must be a non-empty string');
  }
  return Module._load(id, this, false);
};

function makeRequireFunction(module) {
  const require = function require(path) {
    return module.require(path);
  };
  const resolve = function resolve(request, options) {
    validateString(request, 'request');
    return Module._resolveFilename(request, module, false, options);
  };
  resolve.paths = function paths(request) {
    validateString(request, 'request');
    return Module._resolveLookupPaths(request, module);
  };
  require.resolve = resolve;
  require.main = mainModule;
  require.extensions = Module._extensions;
  require.cache = Module._cache;
  return require;
}

// `format` is "commonjs", "module", or nothing: then the syntax decides.
Module.prototype._compile = function _compile(content, filename, format) {
  if (format === 'module') {
    requireESModule(this, filename);
    return undefined;
  }
  const compiled = binding.compile(content, filename, format || '',
                                   this === mainModule);
  if (compiled === null) {
    requireESModule(this, filename);
    return undefined;
  }
  const exports = this.exports;
  call(addTo, executing, this);
  try {
    return ReflectApply(compiled, exports, [
      exports, makeRequireFunction(this), this, filename,
      binding.dirname(filename),
    ]);
  } finally {
    call(deleteFrom, executing, this);
  }
};

Module._extensions['.js'] = function js(module, filename) {
  // `format` first, which reports a broken package.json.
  const format = binding.format(filename);
  if (format === 'module') {
    requireESModule(module, filename);
    return;
  }
  module._compile(binding.readFile(filename), filename, format || undefined);
};

Module._extensions['.json'] = function json(module, filename) {
  const content = binding.readFile(filename);
  try {
    module.exports = JSONParse(content);
  } catch (error) {
    error.message = `${filename}: ${error.message}`;
    throw error;
  }
};

Module._extensions['.node'] = function node(module, filename) {
  throw new codes.ERR_NOT_SUPPORTED_YET(`A native addon (${filename})`);
};

function fileURLPath(url) {
  let path = call(slice, url, 'file://'.length);
  if (call(startsWith, path, 'localhost/')) path = call(slice, path, 9);
  return call(startsWith, path, '/') ? DecodeURIComponent(path) : null;
}

Module.createRequire = function createRequire(filename) {
  let path = null;
  const url = filename !== null && typeof filename === 'object'
    ? filename.href : filename;
  if (typeof url === 'string') {
    if (call(startsWith, url, 'file://')) path = fileURLPath(url);
    else if (url === filename && call(startsWith, url, '/')) path = url;
  }
  if (path === null) {
    throw new codes.ERR_INVALID_ARG_VALUE(
      'filename', filename,
      'must be a file URL object, file URL string, or absolute path string');
  }
  // A directory stands for a file in it.
  if (call(endsWith, path, '/')) path = binding.join(path, 'noop.js');
  const module = new Module(path);
  module.filename = path;
  module.paths = Module._nodeModulePaths(binding.dirname(path));
  return makeRequireFunction(module);
};

// The `module` of -e, -p and standard input, named as Node names it.
function makeEvalModule(name) {
  const module = new Module(name);
  module.path = '.';
  module.filename = binding.join(binding.cwd(), name);
  module.paths = Module._nodeModulePaths(binding.cwd());
  return module;
}

// Whether the CommonJS file `filename` is running: an ES module loaded by
// `require` cannot import it then.
function isExecuting(filename) {
  const module = Module._cache[filename];
  return module !== undefined && call(isIn, executing, module);
}

// As Node, emitted at once, so that it comes before the error.
function warnNotModule(filename) {
  const warning = new SafeError(
    `Failed to load the ES module: ${filename}. Make sure to set "type": ` +
    '"module" in the nearest package.json file or use the .mjs extension.');
  warning.name = 'Warning';
  requireBuiltin('process').emit('warning', warning);
}

function runMain(filename) {
  Module._load(filename, null, true);
}

module.exports = {
  Module, isExecuting, makeEvalModule, makeRequireFunction, runMain,
  warnNotModule,
};
