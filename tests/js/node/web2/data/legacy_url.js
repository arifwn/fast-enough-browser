// Differential test cases for Node's legacy `url` API and Node URL helpers.
// Run with `node tests/js/node/web2/data/legacy_url.js > tests/js/node/web2/data/legacy_url.json`.
'use strict';

const url = require('url');

function cap(fn) {
  try {
    return { ok: fn() };
  } catch (e) {
    return { err: true, name: e.name, code: e.code || null, message: e.message };
  }
}

function pickUrl(u) {
  if (u === null || typeof u !== 'object') return u;
  return {
    protocol: u.protocol,
    slashes: u.slashes,
    auth: u.auth,
    host: u.host,
    port: u.port,
    hostname: u.hostname,
    hash: u.hash,
    search: u.search,
    query: u.query,
    pathname: u.pathname,
    path: u.path,
    href: u.href,
  };
}

function runLegacyUrlCases() {
  const out = {};

  const parseInputs = [
    ['http://user:pass@Example.COM:8080/p/a/t/h?query=string&x=1#hash', false, false],
    ['http://user:pass@Example.COM:8080/p/a/t/h?query=string&x=1#hash', true, false],
    ['https://EXAMPLE.COM', false, false],
    ['http://user@host/path', false, false],
    ['http://host/path with spaces?a=b c#d e', false, false],
    ['http://bücher.example/p', false, false],
    ['http://[::1]/a', false, false],
    ['http://[::1]:8080/a', false, false],
    ['http://[2001:DB8::1]:80/a', false, false],
    ['file:///etc/hosts', false, false],
    ['file://localhost/etc/hosts', false, false],
    ['http:\\\\example.com\\foo\\bar', false, false],
    ['mailto:a@b.com?subject=hi', false, false],
    ['urn:isbn:0451450523', false, false],
    ['javascript:alert(1)', false, false],
    ['javascript://foo/bar', false, false],
    ['http:/foo/bar', false, false],
    ['custom://host:1234/path?q=1#h', false, false],
    ['custom:/path', false, false],
    ['custom:opaque', false, false],
    ['/relative/path?q=1#h', true, false],
    ['relative/path', false, false],
    ['?only=query#h', true, false],
    ['#only-hash', false, false],
    ['//foo/bar?a=1#b', false, false],
    ['//foo/bar?a=1#b', true, true],
    ['///triple/slash', false, true],
    ['http://host?query', false, false],
    ['http://host#hash', false, false],
    ['http://foo:/bar', false, false],
    ['http://a:b@c:d/e', false, false],
    ['  http://example.com/a  ', false, false],
    ['', false, false],
    ['http://a@b@c/d', false, false],
    ['http://host/p?a=1&a=2&__proto__=x', true, false],
  ];

  out.parseCases = parseInputs.map(([s, pq, sdh]) =>
    cap(() => pickUrl(url.parse(s, pq, sdh)))
  );

  // Ensure parsed query object with parseQueryString=true has null prototype.
  out.parseQueryProtoNull = Object.getPrototypeOf(url.parse('/a?x=1', true).query) === null;

  const formatInputs = [
    ['http://example.com/a b'],
    [{ protocol: 'https', hostname: 'example.com', port: 8443, pathname: 'foo/bar', query: { a: 1, b: [2, 3] }, hash: 'sec' }],
    [{ protocol: 'http:', slashes: true, host: 'a.com', pathname: '/p', search: '?x=1' }],
    [{ pathname: '/a', search: '?x=1', query: { y: 2 } }],
    [{ pathname: '/a', query: { y: 2 } }],
    [{ protocol: 'http', host: 'a:80', hostname: 'b', port: '90' }],
    [{ protocol: 'http:', slashes: true, hostname: '::1', port: 8080, pathname: '/x' }],
    [{ auth: 'u:p', protocol: 'https:', slashes: true, hostname: 'example.com', pathname: '/a?b#c', hash: 'h' }],
    [new URL('https://user:pass@xn--bcher-kva.example:8080/p?a=1#h'), undefined],
    [new URL('https://user:pass@xn--bcher-kva.example:8080/p?a=1#h'), { auth: false }],
    [new URL('https://user:pass@xn--bcher-kva.example:8080/p?a=1#h'), { fragment: false }],
    [new URL('https://user:pass@xn--bcher-kva.example:8080/p?a=1#h'), { search: false }],
    [new URL('https://user:pass@xn--bcher-kva.example:8080/p?a=1#h'), { unicode: true }],
  ];
  out.formatCases = formatInputs.map(([obj, opts]) => cap(() => url.format(obj, opts)));

  const resolveInputs = [
    ['/one/two/three', 'four'],
    ['http://example.com/', '/one'],
    ['http://example.com/one', '/two'],
    ['http://example.com/one/two', '../three'],
    ['http://example.com/one/two?a=1#b', '?c=2'],
    ['http://example.com/one/two?a=1#b', '#d'],
    ['http://a.com/b/c?d=1#e', 'f/g'],
    ['http://a.com/b/c', '//other.com/x'],
    ['http://u:p@a.com/b', '/c'],
    ['http://u:p@a.com/b', 'http://other.com/c'],
    ['http://a.com/b/c?d=1#e', ''],
    ['/a/b/c', '../d'],
    ['a/b/c', '../d'],
    ['http://a.com/b/c', '.'],
    ['http://a.com/b/c/d', '..'],
    ['http://a.com/b/c/', '..'],
  ];
  out.resolveCases = resolveInputs.map(([from, to]) => cap(() => url.resolve(from, to)));

  out.domainCases = [
    '', 'EXAMPLE.COM', 'bücher.example', 'BÜCHER.DE', 'faß.de',
    'invalid\u0000', '127.0.0.1', '[::1]', '::1', 'foo:80', 'foo/bar',
    'foo?a', 'user@foo', '0x7f.1', ' foo ', 'a\t\nb', 'xn--bcher-kva.example',
  ].map((d) => ({
    d,
    ascii: url.domainToASCII(d),
    unicode: url.domainToUnicode(d),
  }));

  out.httpOptionsCases = [
    'https://u:p@[::1]:8080/a?b=1#c',
    'http://example.com/path',
    'http://user@example.com:80/',
  ].map((u) => {
    const opts = url.urlToHttpOptions(new URL(u));
    return { ...opts, nullProto: Object.getPrototypeOf(opts) === null };
  });

  out.fileUrlCases = {
    posixPath: url.fileURLToPath('file:///tmp/a%20b/c.txt', { windows: false }),
    posixUrlObj: url.fileURLToPath(new URL('file:///tmp/foo%23bar'), { windows: false }),
    winPath: url.fileURLToPath('file:///C:/foo/bar%20baz.txt', { windows: true }),
    winUnc: url.fileURLToPath('file://server/share/file.txt', { windows: true }),
    toFilePosix: url.pathToFileURL('/tmp/a b?c#d%e', { windows: false }).href,
    toFilePosixSlash: url.pathToFileURL('/tmp/dir/', { windows: false }).href,
    toFileWin: url.pathToFileURL('C:\\foo\\bar baz\\', { windows: true }).href,
  };

  out.errors = {
    parseNum: cap(() => url.parse(123)),
    formatNum: cap(() => url.format(123)),
    resolveNum1: cap(() => url.resolve(123, 'a')),
    resolveNum2: cap(() => url.resolve('a', 123)),
    domainAsciiMissing: cap(() => url.domainToASCII()),
    domainUnicodeMissing: cap(() => url.domainToUnicode()),
    httpOptsMissing: cap(() => url.urlToHttpOptions()),
    fileToPathMissing: cap(() => url.fileURLToPath()),
    fileToPathScheme: cap(() => url.fileURLToPath('https://example.com/a')),
    fileToPathEncodedSlash: cap(() => url.fileURLToPath('file:///a%2Fb', { windows: false })),
    fileToPathHost: cap(() => url.fileURLToPath('file://other/a', { windows: false })),
    pathToFileNum: cap(() => url.pathToFileURL(123)),
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runLegacyUrlCases(), null, 2) + '\n');
}
