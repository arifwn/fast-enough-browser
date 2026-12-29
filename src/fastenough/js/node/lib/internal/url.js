// WHATWG URL, URLSearchParams, and Node URL utilities (`internal/url`).
'use strict';

const binding = internalBinding('url');
const host = internalBinding('host');
const { codes } = require('internal/errors');
const { inspect } = require('internal/util/inspect');
const { isUint8Array } = require('internal/util/types');

const {
  create: ObjectCreate,
  defineProperty: ObjectDefineProperty,
  getOwnPropertyDescriptor: ObjectGetOwnPropertyDescriptor,
  keys: ObjectKeys,
} = Object;
const { isArray: ArrayIsArray } = Array;
const { ownKeys: ReflectOwnKeys } = Reflect;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const arrayJoin = uncurry(Array.prototype.join);
const arrayPush = uncurry(Array.prototype.push);
const arraySort = uncurry(Array.prototype.sort);
const arraySplice = uncurry(Array.prototype.splice);
const strIncludes = uncurry(String.prototype.includes);
const strIndexOf = uncurry(String.prototype.indexOf);
const strReplace = uncurry(String.prototype.replace);
const strSlice = uncurry(String.prototype.slice);
const strStartsWith = uncurry(String.prototype.startsWith);
const strToLowerCase = uncurry(String.prototype.toLowerCase);
const strToWellFormed = uncurry(String.prototype.toWellFormed);
const RegExpTest = uncurry(RegExp.prototype.test);
const SymbolIterator = Symbol.iterator;
const SymbolToStringTag = Symbol.toStringTag;
const customInspect = Symbol.for('nodejs.util.inspect.custom');

const kUpdate = Symbol('kUpdate');
const kState = Symbol('kState');
const kSearchParams = Symbol('kSearchParams');
const kParams = Symbol('kParams');
const kUrl = Symbol('kUrl');
const kUpdateParams = Symbol('kUpdateParams');

function makeInvalidURL(input) {
  const err = new codes.ERR_INVALID_URL('Invalid URL');
  err.input = input;
  return err;
}

function isURL(value) {
  return value !== null && typeof value === 'object' && value[kState] !== undefined;
}

function checkURL(self) {
  if (!isURL(self)) {
    throw new TypeError('Receiver must be an instance of class URL');
  }
}

function isURLSearchParams(value) {
  return value !== null && typeof value === 'object' && value[kParams] !== undefined;
}

function checkUSP(self) {
  if (!isURLSearchParams(self)) {
    throw new codes.ERR_INVALID_THIS('URLSearchParams');
  }
}

function validateObject(value, name) {
  if (value === null || typeof value !== 'object') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', value);
  }
}

// Iterator prototype for URLSearchParams iterators.
const IteratorProto = ObjectCreate(
  Object.getPrototypeOf([][SymbolIterator]()),
  {
    [SymbolToStringTag]: {
      value: 'URLSearchParams Iterator',
      configurable: true,
    },
  }
);

function createSearchParamsIterator(params, kind) {
  let index = 0;
  const iterator = ObjectCreate(IteratorProto);
  iterator.next = function next() {
    const list = params[kParams];
    if (index >= list.length) {
      return { value: undefined, done: true };
    }
    const pair = list[index++];
    if (kind === 'key') return { value: pair[0], done: false };
    if (kind === 'value') return { value: pair[1], done: false };
    return { value: [pair[0], pair[1]], done: false };
  };
  return iterator;
}

function syncSearchParamsToUrl(params) {
  const url = params[kUrl];
  if (url === null) return;
  const serialized = params.toString();
  const next = url[kUpdate]('searchRaw', serialized);
  url[kState] = next;
}

function parsePairsInto(params, str) {
  if (str.length === 0) {
    params[kParams] = [];
    return;
  }
  const flat = binding.parseSearchParams(str);
  const pairs = [];
  for (let i = 0; i < flat.length; i += 2) {
    arrayPush(pairs, [flat[i], flat[i + 1]]);
  }
  params[kParams] = pairs;
}

class URLSearchParams {
  constructor(init = undefined) {
    this[kParams] = [];
    this[kUrl] = null;

    if (init === undefined) return;

    if ((typeof init === 'object' || typeof init === 'function') && init !== null) {
      const iterMethod = init[SymbolIterator];
      if (iterMethod !== undefined && iterMethod !== null) {
        if (typeof iterMethod !== 'function') {
          throw new codes.ERR_ARG_NOT_ITERABLE('Query pairs');
        }
        const iterator = iterMethod.call(init);
        if (iterator === null || typeof iterator !== 'object') {
          throw new codes.ERR_INVALID_TUPLE();
        }
        for (const pair of init) {
          if (
            pair === null ||
            typeof pair !== 'object' ||
            typeof pair[SymbolIterator] !== 'function'
          ) {
            throw new codes.ERR_INVALID_TUPLE();
          }
          const items = [];
          for (const item of pair) {
            arrayPush(items, strToWellFormed(`${item}`));
            if (items.length > 2) break;
          }
          if (items.length !== 2) {
            throw new codes.ERR_INVALID_TUPLE();
          }
          arrayPush(this[kParams], items);
        }
        return;
      }
      const keys = ObjectKeys(init);
      const seen = ObjectCreate(null);
      for (let i = 0; i < keys.length; i++) {
        const rawKey = keys[i];
        const key = strToWellFormed(rawKey);
        const val = strToWellFormed(`${init[rawKey]}`);
        const prevIdx = seen[key];
        if (prevIdx !== undefined) {
          this[kParams][prevIdx][1] = val;
        } else {
          seen[key] = this[kParams].length;
          arrayPush(this[kParams], [key, val]);
        }
      }
      return;
    }

    let str = `${init}`;
    if (strStartsWith(str, '?')) str = strSlice(str, 1);
    parsePairsInto(this, str);
  }

  [kUpdateParams](str) {
    parsePairsInto(this, str);
  }

  get size() {
    checkUSP(this);
    return this[kParams].length;
  }

  append(name, value) {
    checkUSP(this);
    if (arguments.length < 2) {
      throw new codes.ERR_MISSING_ARGS('name', 'value');
    }
    arrayPush(this[kParams], [strToWellFormed(`${name}`), strToWellFormed(`${value}`)]);
    syncSearchParamsToUrl(this);
  }

  delete(name, value = undefined) {
    checkUSP(this);
    if (arguments.length < 1) {
      throw new codes.ERR_MISSING_ARGS('name');
    }
    const key = strToWellFormed(`${name}`);
    const hasVal = value !== undefined;
    const valStr = hasVal ? strToWellFormed(`${value}`) : undefined;
    const list = this[kParams];
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i][0] === key && (!hasVal || list[i][1] === valStr)) {
        arraySplice(list, i, 1);
      }
    }
    syncSearchParamsToUrl(this);
  }

  get(name) {
    checkUSP(this);
    if (arguments.length < 1) {
      throw new codes.ERR_MISSING_ARGS('name');
    }
    const key = strToWellFormed(`${name}`);
    const list = this[kParams];
    for (let i = 0; i < list.length; i++) {
      if (list[i][0] === key) return list[i][1];
    }
    return null;
  }

  getAll(name) {
    checkUSP(this);
    if (arguments.length < 1) {
      throw new codes.ERR_MISSING_ARGS('name');
    }
    const key = strToWellFormed(`${name}`);
    const list = this[kParams];
    const out = [];
    for (let i = 0; i < list.length; i++) {
      if (list[i][0] === key) arrayPush(out, list[i][1]);
    }
    return out;
  }

  has(name, value = undefined) {
    checkUSP(this);
    if (arguments.length < 1) {
      throw new codes.ERR_MISSING_ARGS('name');
    }
    const key = strToWellFormed(`${name}`);
    const hasVal = value !== undefined;
    const valStr = hasVal ? strToWellFormed(`${value}`) : undefined;
    const list = this[kParams];
    for (let i = 0; i < list.length; i++) {
      if (list[i][0] === key && (!hasVal || list[i][1] === valStr)) {
        return true;
      }
    }
    return false;
  }

  set(name, value) {
    checkUSP(this);
    if (arguments.length < 2) {
      throw new codes.ERR_MISSING_ARGS('name', 'value');
    }
    const key = strToWellFormed(`${name}`);
    const valStr = strToWellFormed(`${value}`);
    const list = this[kParams];
    let found = false;
    for (let i = 0; i < list.length; i++) {
      if (list[i][0] === key) {
        if (!found) {
          list[i][1] = valStr;
          found = true;
        } else {
          arraySplice(list, i, 1);
          i--;
        }
      }
    }
    if (!found) {
      arrayPush(list, [key, valStr]);
    }
    syncSearchParamsToUrl(this);
  }

  sort() {
    checkUSP(this);
    arraySort(this[kParams], (a, b) => {
      if (a[0] === b[0]) return 0;
      return a[0] > b[0] ? 1 : -1;
    });
    syncSearchParamsToUrl(this);
  }

  entries() {
    checkUSP(this);
    return createSearchParamsIterator(this, 'key+value');
  }

  keys() {
    checkUSP(this);
    return createSearchParamsIterator(this, 'key');
  }

  values() {
    checkUSP(this);
    return createSearchParamsIterator(this, 'value');
  }

  forEach(callback, thisArg = undefined) {
    checkUSP(this);
    if (typeof callback !== 'function') {
      throw new codes.ERR_INVALID_ARG_TYPE('callback', 'function', callback);
    }
    const list = this[kParams];
    for (let i = 0; i < list.length; i++) {
      const pair = list[i];
      callback.call(thisArg, pair[1], pair[0], this);
    }
  }

  toString() {
    checkUSP(this);
    const list = this[kParams];
    if (list.length === 0) return '';
    const flat = [];
    for (let i = 0; i < list.length; i++) {
      arrayPush(flat, list[i][0], list[i][1]);
    }
    return binding.serializeSearchParams(flat);
  }

  [customInspect](depth, options) {
    checkUSP(this);
    const stylize = options.stylize || ((s) => s);
    if (depth < 0) return stylize('[Object]', 'special');
    const list = this[kParams];
    if (list.length === 0) return 'URLSearchParams {}';
    const next = { ...options, depth: options.depth === null ? null : options.depth - 1 };
    const parts = [];
    let totalLen = 0;
    for (let i = 0; i < list.length; i++) {
      const entry = `${inspect(list[i][0], next)} => ${inspect(list[i][1], next)}`;
      arrayPush(parts, entry);
      totalLen += entry.length;
    }
    const breakLength = options.breakLength ?? 80;
    if (totalLen + parts.length * 2 + 20 > breakLength) {
      return `URLSearchParams {\n  ${arrayJoin(parts, ',\n  ')}\n}`;
    }
    return `URLSearchParams { ${arrayJoin(parts, ', ')} }`;
  }
}

ObjectDefineProperty(URLSearchParams.prototype, SymbolToStringTag, {
  value: 'URLSearchParams',
  configurable: true,
});
ObjectDefineProperty(URLSearchParams.prototype, SymbolIterator, {
  value: URLSearchParams.prototype.entries,
  writable: true,
  enumerable: false,
  configurable: true,
});
for (const key of [
  'size', 'append', 'delete', 'get', 'getAll', 'has', 'set',
  'sort', 'entries', 'forEach', 'keys', 'values', 'toString',
]) {
  ObjectDefineProperty(URLSearchParams.prototype, key, {
    enumerable: true,
    configurable: true,
  });
}

// Tuple indices returned by binding.parse / update:
// 0: href, 1: origin, 2: protocol, 3: username, 4: password,
// 5: host, 6: hostname, 7: port, 8: pathname, 9: search, 10: hash.
function initURLFromParsed(instance, parsed) {
  instance[kUpdate] = parsed[0];
  instance[kState] = [
    parsed[1], parsed[2], parsed[3], parsed[4], parsed[5],
    parsed[6], parsed[7], parsed[8], parsed[9], parsed[10], parsed[11],
  ];
  instance[kSearchParams] = null;
}

class URL {
  constructor(input, base = undefined) {
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('url');
    }
    const inputStr = strToWellFormed(`${input}`);
    const baseStr = base === undefined ? undefined : strToWellFormed(`${base}`);
    const parsed = binding.parse(inputStr, baseStr);
    if (parsed === null) {
      throw makeInvalidURL(inputStr);
    }
    initURLFromParsed(this, parsed);
  }

  get href() {
    checkURL(this);
    return this[kState][0];
  }

  set href(value) {
    checkURL(this);
    const str = strToWellFormed(`${value}`);
    const next = this[kUpdate]('href', str);
    if (next === null) {
      throw makeInvalidURL(str);
    }
    this[kState] = next;
    if (this[kSearchParams] !== null) {
      this[kSearchParams][kUpdateParams](strSlice(next[9], 1));
    }
  }

  get origin() {
    checkURL(this);
    return this[kState][1];
  }

  get protocol() {
    checkURL(this);
    return this[kState][2];
  }

  set protocol(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('protocol', `${value}`);
  }

  get username() {
    checkURL(this);
    return this[kState][3];
  }

  set username(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('username', `${value}`);
  }

  get password() {
    checkURL(this);
    return this[kState][4];
  }

  set password(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('password', `${value}`);
  }

  get host() {
    checkURL(this);
    return this[kState][5];
  }

  set host(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('host', `${value}`);
  }

  get hostname() {
    checkURL(this);
    return this[kState][6];
  }

  set hostname(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('hostname', `${value}`);
  }

  get port() {
    checkURL(this);
    return this[kState][7];
  }

  set port(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('port', `${value}`);
  }

  get pathname() {
    checkURL(this);
    return this[kState][8];
  }

  set pathname(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('pathname', `${value}`);
  }

  get search() {
    checkURL(this);
    return this[kState][9];
  }

  set search(value) {
    checkURL(this);
    const next = this[kUpdate]('search', `${value}`);
    this[kState] = next;
    if (this[kSearchParams] !== null) {
      this[kSearchParams][kUpdateParams](strSlice(next[9], 1));
    }
  }

  get searchParams() {
    checkURL(this);
    let sp = this[kSearchParams];
    if (sp === null) {
      sp = new URLSearchParams();
      parsePairsInto(sp, strSlice(this[kState][9], 1));
      sp[kUrl] = this;
      this[kSearchParams] = sp;
    }
    return sp;
  }

  get hash() {
    checkURL(this);
    return this[kState][10];
  }

  set hash(value) {
    checkURL(this);
    this[kState] = this[kUpdate]('hash', `${value}`);
  }

  toString() {
    checkURL(this);
    return this[kState][0];
  }

  toJSON() {
    checkURL(this);
    return this[kState][0];
  }

  [customInspect](depth, options) {
    if (!isURL(this)) {
      throw new codes.ERR_INVALID_THIS('URL');
    }
    if (depth < 0) return 'URL {}';
    const opts = {
      ...options,
      depth: options.depth === null ? null : options.depth - 1,
    };
    const state = this[kState];
    const obj = {
      href: state[0],
      origin: state[1],
      protocol: state[2],
      username: state[3],
      password: state[4],
      host: state[5],
      hostname: state[6],
      port: state[7],
      pathname: state[8],
      search: state[9],
      searchParams: this.searchParams,
      hash: state[10],
    };
    return `URL ${inspect(obj, opts)}`;
  }

  static parse(input, base = undefined) {
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('url');
    }
    const parsed = binding.parse(
      `${input}`,
      base === undefined ? undefined : `${base}`
    );
    if (parsed === null) return null;
    const u = ObjectCreate(URL.prototype);
    initURLFromParsed(u, parsed);
    return u;
  }

  static canParse(input, base = undefined) {
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('url');
    }
    return binding.canParse(
      `${input}`,
      base === undefined ? undefined : `${base}`
    );
  }

  static createObjectURL(obj) {
    throw new codes.ERR_INVALID_ARG_TYPE('obj', 'Blob', obj);
  }

  static revokeObjectURL(url) {
    if (arguments.length === 0) {
      throw new codes.ERR_MISSING_ARGS('url');
    }
  }
}

ObjectDefineProperty(URL.prototype, SymbolToStringTag, {
  value: 'URL',
  configurable: true,
});
for (const key of [
  'toString', 'href', 'origin', 'protocol', 'username', 'password',
  'host', 'hostname', 'port', 'pathname', 'search', 'searchParams',
  'hash', 'toJSON',
]) {
  ObjectDefineProperty(URL.prototype, key, {
    enumerable: true,
    configurable: true,
  });
}

// Node URL utilities -------------------------------------------------------

function domainToASCII(domain) {
  if (arguments.length === 0) {
    throw new codes.ERR_MISSING_ARGS('domain');
  }
  return binding.domainToASCII(strToWellFormed(`${domain}`));
}

function domainToUnicode(domain) {
  if (arguments.length === 0) {
    throw new codes.ERR_MISSING_ARGS('domain');
  }
  return binding.domainToUnicode(strToWellFormed(`${domain}`));
}

function toPathIfFileURL(fileURLOrPath) {
  if (!isURL(fileURLOrPath)) return fileURLOrPath;
  return fileURLToPath(fileURLOrPath);
}

function fileURLToPath(path, options = undefined) {
  let url;
  if (typeof path === 'string') {
    url = new URL(path);
  } else if (isURL(path)) {
    url = path;
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE('path', ['string', 'URL'], path);
  }
  const windows = options?.windows ?? (host.platform === 'win32');
  if (url.protocol !== 'file:') {
    throw new codes.ERR_INVALID_URL_SCHEME('file');
  }
  return windows ? getPathFromURLWin32(url) : getPathFromURLPosix(url);
}

function fileURLToPathBuffer(path, options = undefined) {
  let url;
  if (typeof path === 'string') {
    url = new URL(path);
  } else if (isURL(path)) {
    url = path;
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE('path', ['string', 'URL'], path);
  }
  const windows = options?.windows ?? (host.platform === 'win32');
  if (url.protocol !== 'file:') {
    throw new codes.ERR_INVALID_URL_SCHEME('file');
  }
  if (windows) {
    const { Buffer } = require('buffer');
    return Buffer.from(getPathFromURLWin32(url));
  }
  if (url.hostname !== '') {
    throw new codes.ERR_INVALID_FILE_URL_HOST(host.platform);
  }
  const pathname = url.pathname;
  for (let n = 0; n < pathname.length; n++) {
    if (pathname[n] === '%') {
      const third = pathname.codePointAt(n + 2) | 0x20;
      if (pathname[n + 1] === '2' && third === 102) {
        throw new codes.ERR_INVALID_FILE_URL_PATH(
          'must not include encoded / characters'
        );
      }
    }
  }
  const { Buffer } = require('buffer');
  return Buffer.from(binding.toFileURLBuffer(url.href));
}

function getPathFromURLWin32(url) {
  const hostname = url.hostname;
  let pathname = url.pathname;
  for (let n = 0; n < pathname.length; n++) {
    if (pathname[n] === '%') {
      const third = pathname.codePointAt(n + 2) | 0x20;
      if (
        (pathname[n + 1] === '2' && third === 102) ||
        (pathname[n + 1] === '5' && third === 99)
      ) {
        throw new codes.ERR_INVALID_FILE_URL_PATH(
          'must not include encoded \\ or / characters'
        );
      }
    }
  }
  pathname = strReplace(pathname, /\//g, '\\');
  pathname = decodeURIComponent(pathname);
  if (hostname !== '') {
    return `\\\\${hostname}${pathname}`;
  }
  const letter = pathname.codePointAt(1) | 0x20;
  const sep = pathname[2];
  if (letter < 97 || letter > 122 || sep !== ':') {
    throw new codes.ERR_INVALID_FILE_URL_PATH('must be absolute');
  }
  return strSlice(pathname, 1);
}

function getPathFromURLPosix(url) {
  if (url.hostname !== '') {
    throw new codes.ERR_INVALID_FILE_URL_HOST(host.platform);
  }
  const pathname = url.pathname;
  for (let n = 0; n < pathname.length; n++) {
    if (pathname[n] === '%') {
      const third = pathname.codePointAt(n + 2) | 0x20;
      if (pathname[n + 1] === '2' && third === 102) {
        throw new codes.ERR_INVALID_FILE_URL_PATH(
          'must not include encoded / characters'
        );
      }
    }
  }
  return decodeURIComponent(pathname);
}

function pathToFileURL(filepath, options = undefined) {
  if (typeof filepath !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('path', 'string', filepath);
  }
  const windows = options?.windows ?? (host.platform === 'win32');
  const pathMod = windows ? require('path').win32 : require('path').posix;
  let resolved = pathMod.resolve(filepath);
  // Keep trailing slash if filepath ended with separator.
  const isTrailingSep = filepath.length > 0 &&
    (filepath[filepath.length - 1] === '/' ||
      (windows && filepath[filepath.length - 1] === '\\'));
  if (isTrailingSep && resolved[resolved.length - 1] !== pathMod.sep) {
    resolved += pathMod.sep;
  }
  if (windows) {
    if (strStartsWith(resolved, '\\\\')) {
      const outURL = new URL('file://');
      const idx = strIndexOf(resolved, '\\', 2);
      const hostname = idx === -1 ? strSlice(resolved, 2) : strSlice(resolved, 2, idx);
      const rest = idx === -1 ? '/' : strReplace(strSlice(resolved, idx), /\\/g, '/');
      outURL.hostname = hostname;
      outURL.pathname = encodePathChars(rest);
      return outURL;
    }
    return new URL(`file:///${encodePathChars(strReplace(resolved, /\\/g, '/'))}`);
  }
  return new URL(`file://${binding.encodeFsPath(resolved)}`);
}

function encodePathChars(filepath) {
  let out = '';
  for (let i = 0; i < filepath.length; i++) {
    const ch = filepath[i];
    if (ch === '%') out += '%25';
    else if (ch === '\\') out += '%5C';
    else if (ch === '\n') out += '%0A';
    else if (ch === '\r') out += '%0D';
    else if (ch === '\t') out += '%09';
    else if (ch === '?') out += '%3F';
    else if (ch === '#') out += '%23';
    else out += ch;
  }
  return out;
}

function urlToHttpOptions(url) {
  validateObject(url, 'url');
  const options = ObjectCreate(null);
  options.protocol = url.protocol;
  if (url.hostname && strStartsWith(url.hostname, '[')) {
    options.hostname = strSlice(url.hostname, 1, -1);
  } else {
    options.hostname = url.hostname;
  }
  options.hash = url.hash;
  options.search = url.search;
  options.pathname = url.pathname;
  options.path = `${url.pathname || ''}${url.search || ''}`;
  options.href = url.href;
  if (url.port !== '') {
    options.port = Number(url.port);
  }
  if (url.username || url.password) {
    options.auth = `${decodeURIComponent(url.username)}:${decodeURIComponent(url.password)}`;
  }
  return options;
}

module.exports = {
  URL,
  URLSearchParams,
  isURL,
  isURLSearchParams,
  domainToASCII,
  domainToUnicode,
  fileURLToPath,
  fileURLToPathBuffer,
  pathToFileURL,
  urlToHttpOptions,
  toPathIfFileURL,
};
