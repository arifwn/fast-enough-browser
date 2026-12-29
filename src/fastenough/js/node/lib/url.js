// Node's `url` module: legacy URL API and WHATWG URL re-exports.
'use strict';

const querystring = require('querystring');
const { codes } = require('internal/errors');
const {
  URL,
  URLSearchParams,
  isURL,
  domainToASCII,
  domainToUnicode,
  fileURLToPath,
  fileURLToPathBuffer,
  pathToFileURL,
  urlToHttpOptions,
} = require('internal/url');

const { prototype: objProto } = Object;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const hasOwn = uncurry(objProto.hasOwnProperty);
const strCharCodeAt = uncurry(String.prototype.charCodeAt);
const strIndexOf = uncurry(String.prototype.indexOf);
const strLastIndexOf = uncurry(String.prototype.lastIndexOf);
const strSlice = uncurry(String.prototype.slice);
const strStartsWith = uncurry(String.prototype.startsWith);
const strToLowerCase = uncurry(String.prototype.toLowerCase);
const strTrim = uncurry(String.prototype.trim);
const strReplace = uncurry(String.prototype.replace);
const strSplit = uncurry(String.prototype.split);
const arrayJoin = uncurry(Array.prototype.join);
const arrayPop = uncurry(Array.prototype.pop);
const arrayPush = uncurry(Array.prototype.push);

const SLASHED_PROTOCOLS = new Set([
  'http:', 'https:', 'ftp:', 'gopher:', 'file:', 'ws:', 'wss:',
]);
const HOSTLESS_PROTOCOLS = new Set(['javascript:']);

let dep0169Warned = false;
function warnDep0169() {
  if (dep0169Warned) return;
  dep0169Warned = true;
  const proc = globalThis.process;
  if (proc && !proc.noDeprecation && typeof proc.emitWarning === 'function') {
    proc.emitWarning(
      '`url.parse()` behavior is not standardized and prone to errors that ' +
      'have security implications. Use the WHATWG URL API instead. CVEs are ' +
      'not issued for `url.parse()` vulnerabilities.',
      'DeprecationWarning',
      'DEP0169'
    );
  }
}

function encodeLegacyUnsafe(text, alsoEscapeHash = false) {
  let out = '';
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    const code = strCharCodeAt(text, i);
    const escapeThis =
      code <= 0x20 ||
      code === 0x7f ||
      ch === '"' ||
      ch === '<' ||
      ch === '>' ||
      ch === '`' ||
      ch === '{' ||
      ch === '}' ||
      ch === '|' ||
      ch === '^' ||
      ch === '\\' ||
      (alsoEscapeHash && ch === '#');
    if (escapeThis) {
      out += code < 0x10
        ? `%0${code.toString(16).toUpperCase()}`
        : `%${code.toString(16).toUpperCase()}`;
    } else {
      out += ch;
    }
  }
  return out;
}

function normalizeDotSegments(segments) {
  const stack = [];
  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i];
    if (seg === '.') {
      if (i === segments.length - 1) arrayPush(stack, '');
    } else if (seg === '..') {
      if (stack.length > 0 && stack[stack.length - 1] !== '..') {
        if (stack.length > 1 || stack[0] !== '') arrayPop(stack);
      } else {
        arrayPush(stack, '..');
      }
      if (i === segments.length - 1 && stack[stack.length - 1] !== '') {
        arrayPush(stack, '');
      }
    } else {
      arrayPush(stack, seg);
    }
  }
  return stack;
}

function Url() {
  this.protocol = null;
  this.slashes = null;
  this.auth = null;
  this.host = null;
  this.port = null;
  this.hostname = null;
  this.hash = null;
  this.search = null;
  this.query = null;
  this.pathname = null;
  this.path = null;
  this.href = null;
}

Url.prototype.parseHost = function parseHost() {
  const host = this.host;
  if (host === null) return;
  if (strStartsWith(host, '[')) {
    const closeIdx = strIndexOf(host, ']');
    if (closeIdx !== -1) {
      this.hostname = strSlice(host, 1, closeIdx);
      const after = strSlice(host, closeIdx + 1);
      if (strStartsWith(after, ':') && after.length > 1) {
        this.port = strSlice(after, 1);
      } else {
        this.port = null;
        this.host = strSlice(host, 0, closeIdx + 1);
      }
      return;
    }
  }
  const colonIdx = strIndexOf(host, ':');
  if (colonIdx !== -1) {
    const portPart = strSlice(host, colonIdx + 1);
    this.hostname = strSlice(host, 0, colonIdx);
    if (portPart.length > 0) {
      this.port = portPart;
    } else {
      this.port = null;
      this.host = this.hostname;
    }
  } else {
    this.hostname = host;
    this.port = null;
  }
};

Url.prototype.parse = function parse(url, parseQueryString, slashesDenoteHost) {
  if (typeof url !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('url', 'string', url);
  }
  let rest = strTrim(url);
  if (rest.length === 0) {
    this.href = '';
    return this;
  }

  // Extract protocol if present.
  const protoMatch = /^([a-z0-9.+-]+:)/i.exec(rest);
  let proto = '';
  let lowerProto = '';
  if (protoMatch) {
    proto = protoMatch[1];
    lowerProto = strToLowerCase(proto);
    this.protocol = lowerProto;
    rest = strSlice(rest, proto.length);
  }

  const isSlashedProto = SLASHED_PROTOCOLS.has(lowerProto);
  const isHostless = HOSTLESS_PROTOCOLS.has(lowerProto) ||
    (isSlashedProto && !strStartsWith(rest, '//') && !strStartsWith(rest, '\\\\'));

  // Normalize backslashes in slashed protocols before ? or #.
  if (isSlashedProto) {
    let cutoff = rest.length;
    const q = strIndexOf(rest, '?');
    const h = strIndexOf(rest, '#');
    if (q !== -1 && q < cutoff) cutoff = q;
    if (h !== -1 && h < cutoff) cutoff = h;
    rest = strReplace(strSlice(rest, 0, cutoff), /\\/g, '/') + strSlice(rest, cutoff);
  }

  let hasSlashes = false;
  if (!HOSTLESS_PROTOCOLS.has(lowerProto) && strStartsWith(rest, '//')) {
    if (lowerProto !== '' || slashesDenoteHost) {
      hasSlashes = true;
      this.slashes = true;
      rest = strSlice(rest, 2);
    }
  }

  // Parse authority when slashes are present or protocol carries an authority.
  if (hasSlashes || (lowerProto !== '' && !isHostless && !strStartsWith(rest, '/'))) {
    let endAuth = rest.length;
    for (const sep of ['/', '?', '#']) {
      const idx = strIndexOf(rest, sep);
      if (idx !== -1 && idx < endAuth) endAuth = idx;
    }
    const authority = strSlice(rest, 0, endAuth);
    rest = strSlice(rest, endAuth);

    const atIdx = strLastIndexOf(authority, '@');
    let hostPart = authority;
    if (atIdx !== -1) {
      this.auth = encodeLegacyUnsafe(strSlice(authority, 0, atIdx), true);
      hostPart = strSlice(authority, atIdx + 1);
    }

    // Parse hostPart into hostname, port, host.
    if (strStartsWith(hostPart, '[')) {
      const closeIdx = strIndexOf(hostPart, ']');
      if (closeIdx !== -1) {
        const inner = strToLowerCase(strSlice(hostPart, 1, closeIdx));
        const after = strSlice(hostPart, closeIdx + 1);
        let port = null;
        if (strStartsWith(after, ':') && after.length > 1) {
          port = strSlice(after, 1);
          if (!/^\d+$/.test(port)) {
            throw new codes.ERR_INVALID_ARG_VALUE('url', 'Invalid port in url', url);
          }
          this.host = `[${inner}]:${port}`;
        } else {
          this.host = `[${inner}]`;
        }
        this.hostname = inner;
        this.port = port;
      } else {
        this.host = strToLowerCase(hostPart);
        this.parseHost();
      }
    } else {
      const colonIdx = strIndexOf(hostPart, ':');
      let rawHostname = hostPart;
      let port = null;
      if (colonIdx !== -1) {
        rawHostname = strSlice(hostPart, 0, colonIdx);
        const portPart = strSlice(hostPart, colonIdx + 1);
        if (portPart.length > 0) {
          if (!/^\d+$/.test(portPart)) {
            throw new codes.ERR_INVALID_ARG_VALUE('url', 'Invalid port in url', url);
          }
          port = portPart;
        }
      }
      let asciiHost = strToLowerCase(rawHostname);
      if (/[^\x00-\x7f]/.test(asciiHost)) {
        asciiHost = domainToASCII(asciiHost) || asciiHost;
      }
      this.hostname = asciiHost;
      this.port = port;
      this.host = port !== null ? `${asciiHost}:${port}` : asciiHost;
    }

    if (rest === '' && isSlashedProto) rest = '/';
  } else if (lowerProto !== '' && !isHostless && strStartsWith(rest, '/')) {
    this.host = '';
    this.hostname = '';
  }

  // Split #hash.
  const hashIdx = strIndexOf(rest, '#');
  if (hashIdx !== -1) {
    this.hash = encodeLegacyUnsafe(strSlice(rest, hashIdx));
    rest = strSlice(rest, 0, hashIdx);
  }

  // Split ?search.
  const queryIdx = strIndexOf(rest, '?');
  if (queryIdx !== -1) {
    const rawSearch = encodeLegacyUnsafe(strSlice(rest, queryIdx));
    this.search = rawSearch;
    const rawQuery = strSlice(rawSearch, 1);
    this.query = parseQueryString ? querystring.parse(rawQuery) : rawQuery;
    rest = strSlice(rest, 0, queryIdx);
  }

  if (rest.length > 0) {
    this.pathname = encodeLegacyUnsafe(rest);
  } else if ((hasSlashes || isSlashedProto) && !isHostless && this.host !== null) {
    this.pathname = '/';
  }

  if (this.pathname !== null || this.search !== null) {
    this.path = `${this.pathname || ''}${this.search || ''}`;
  }

  this.href = this.format();
  return this;
};

Url.prototype.format = function format() {
  let auth = this.auth || '';
  if (auth) {
    auth = `${strReplace(encodeLegacyUnsafe(auth), /@/g, '%40')}@`;
  }
  let protocol = this.protocol || '';
  let pathname = this.pathname || '';
  let hash = this.hash || '';
  let host = false;
  let query = '';

  if (this.host !== undefined && this.host !== null) {
    host = auth + this.host;
  } else if (this.hostname !== undefined && this.hostname !== null) {
    const needsBrackets = strIndexOf(this.hostname, ':') !== -1 &&
      !strStartsWith(this.hostname, '[');
    const name = needsBrackets ? `[${this.hostname}]` : this.hostname;
    host = auth + name + (this.port ? `:${this.port}` : '');
  }

  if (this.query !== null && typeof this.query === 'object') {
    query = querystring.stringify(this.query);
  }

  let search = this.search || (query ? `?${query}` : '');
  if (protocol && !protocol.endsWith(':')) protocol += ':';

  if (this.slashes || ((!protocol || SLASHED_PROTOCOLS.has(protocol)) && host !== false)) {
    host = `//${host || ''}`;
    if (pathname && pathname[0] !== '/') pathname = `/${pathname}`;
  } else if (host === false) {
    host = '';
  }

  if (hash && hash[0] !== '#') hash = `#${hash}`;
  if (search && search[0] !== '?') search = `?${search}`;

  pathname = strReplace(pathname, /[?#]/g, (m) => encodeURIComponent(m));
  search = strReplace(search, /#/g, '%23');

  return `${protocol}${host}${pathname}${search}${hash}`;
};

Url.prototype.resolveObject = function resolveObject(relative) {
  let rel;
  if (typeof relative === 'string') {
    rel = new Url();
    rel.parse(relative, false, true);
  } else if (relative && typeof relative === 'object') {
    rel = relative;
  } else {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'relative', ['object', 'string'], relative
    );
  }

  const result = new Url();
  for (const key of Object.keys(this)) {
    result[key] = this[key];
  }

  result.hash = rel.hash;
  if (rel.href === '') {
    result.href = result.format();
    return result;
  }

  if (rel.slashes && !rel.protocol) {
    for (const key of ['auth', 'host', 'hostname', 'port', 'pathname', 'search', 'query']) {
      if (hasOwn(rel, key)) result[key] = rel[key];
    }
    if (result.pathname === null && result.search === null) {
      result.path = null;
    } else {
      result.path = `${result.pathname || ''}${result.search || ''}`;
    }
    result.href = result.format();
    return result;
  }

  if (rel.protocol && (
    rel.protocol !== result.protocol ||
    rel.slashes ||
    !SLASHED_PROTOCOLS.has(rel.protocol)
  )) {
    return rel instanceof Url ? rel : Object.assign(new Url(), rel);
  }

  const basePath = result.pathname || '';
  if (rel.pathname) {
    if (strStartsWith(rel.pathname, '/')) {
      const segs = normalizeDotSegments(strSplit(rel.pathname, '/'));
      result.pathname = arrayJoin(segs, '/');
    } else {
      const baseSegs = basePath ? strSplit(basePath, '/') : [''];
      if (baseSegs.length > 0) arrayPop(baseSegs);
      const relSegs = strSplit(rel.pathname, '/');
      const combined = normalizeDotSegments([...baseSegs, ...relSegs]);
      if (basePath && !strStartsWith(basePath, '/') && combined[0] === '') {
        combined.shift();
      }
      result.pathname = arrayJoin(combined, '/');
    }
    result.search = rel.search;
    result.query = rel.query;
  } else if (rel.search) {
    result.search = rel.search;
    result.query = rel.query;
  }

  if (result.pathname !== null || result.search !== null) {
    result.path = `${result.pathname || ''}${result.search || ''}`;
  } else {
    result.path = null;
  }
  result.href = result.format();
  return result;
};

Url.prototype.resolve = function resolve(relative) {
  if (typeof relative !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('url', 'string', relative);
  }
  return this.resolveObject(relative).format();
};

function urlParse(url, parseQueryString = false, slashesDenoteHost = false) {
  warnDep0169();
  if (url instanceof Url) return url;
  const u = new Url();
  u.parse(url, parseQueryString, slashesDenoteHost);
  return u;
}

function formatWHATWG(urlObj, options) {
  let auth = true;
  let fragment = true;
  let search = true;
  let unicode = false;

  if (options !== undefined) {
    if (typeof options !== 'object' || options === null) {
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
    if (options.auth !== undefined) auth = Boolean(options.auth);
    if (options.fragment !== undefined) fragment = Boolean(options.fragment);
    if (options.search !== undefined) search = Boolean(options.search);
    if (options.unicode !== undefined) unicode = Boolean(options.unicode);
  }

  let out = urlObj.protocol;
  const hasHost = urlObj.host !== '' || urlObj.protocol === 'file:';
  if (hasHost) {
    out += '//';
    if (auth && (urlObj.username || urlObj.password)) {
      out += urlObj.username;
      if (urlObj.password) out += `:${urlObj.password}`;
      out += '@';
    }
    let hostname = urlObj.hostname;
    if (unicode && hostname && !strStartsWith(hostname, '[')) {
      hostname = domainToUnicode(hostname) || hostname;
    }
    out += hostname;
    if (urlObj.port) out += `:${urlObj.port}`;
  }
  out += urlObj.pathname;
  if (search && urlObj.search) out += urlObj.search;
  if (fragment && urlObj.hash) out += urlObj.hash;
  return out;
}

function urlFormat(urlObject, options) {
  if (typeof urlObject === 'string') {
    return urlParse(urlObject).format();
  }
  if (typeof urlObject !== 'object' || urlObject === null) {
    throw new codes.ERR_INVALID_ARG_TYPE('urlObject', ['Object', 'string'], urlObject);
  }
  if (isURL(urlObject)) {
    return formatWHATWG(urlObject, options);
  }
  return Url.prototype.format.call(urlObject);
}

function urlResolve(from, to) {
  if (typeof from !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('url', 'string', from);
  }
  if (typeof to !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE('url', 'string', to);
  }
  const base = new Url();
  base.parse(from, false, true);
  return base.resolve(to);
}

function urlResolveObject(source, relative) {
  if (!source) return relative;
  const base = typeof source === 'string' ? (() => {
    const u = new Url();
    u.parse(source, false, true);
    return u;
  })() : source;
  return base.resolveObject(relative);
}

module.exports = {
  Url,
  parse: urlParse,
  resolve: urlResolve,
  resolveObject: urlResolveObject,
  format: urlFormat,
  URL,
  URLSearchParams,
  domainToASCII,
  domainToUnicode,
  pathToFileURL,
  fileURLToPath,
  fileURLToPathBuffer,
  urlToHttpOptions,
};
