// Generates path.json: Node's output for posix and win32 path operations.
// Run: node tests/js/node/lib/data/path.mjs > tests/js/node/lib/data/path.json
import path from 'node:path';

process.chdir('/tmp');

const singleInputs = [
  '',
  '.',
  '..',
  './',
  '../',
  '/',
  '//',
  '///',
  '\\',
  '\\\\',
  '\\\\\\',
  '/foo/bar/baz/asdf/quux.html',
  '/foo/bar/baz/asdf/quux',
  '/foo/bar/baz/asdf/quux/',
  '/foo//bar///baz/./asdf/../quux.html',
  'foo/bar/baz/',
  'a/..',
  'a/../',
  'a/../..',
  '/a/../..',
  '../../a/b',
  '/..',
  '//a',
  '///a',
  '//a/b',
  '//a//b/',
  'index.html',
  'index.coffee.md',
  'index.',
  'index',
  '.index',
  '.bashrc',
  '.bashrc.bak',
  '..a',
  '...',
  'a.',
  'a.b/c',
  'C:',
  'C:.',
  'C:foo',
  'C:foo\\bar',
  'C:/',
  'C:\\',
  'C:\\temp\\\\foo\\bar\\..\\',
  'C:\\\\foo\\\\bar',
  'c:\\a\\b\\c.txt',
  'D:/a/b/',
  '\\\\server\\share',
  '\\\\server\\share\\',
  '\\\\server\\share\\x',
  '\\\\server\\share\\foo\\bar\\..\\baz',
  '\\\\server\\share\\..\\y',
  '\\\\?\\C:\\foo\\bar',
  '\\\\.\\C:\\foo\\bar',
  '\\\\?\\UNC\\server\\share\\a',
  '//server/share/file.ext',
];

const basenameCases = [
  ['/foo/bar/baz/asdf/quux.html'],
  ['/foo/bar/baz/asdf/quux.html', '.html'],
  ['/foo/bar/baz/asdf/quux.html', '.md'],
  ['/foo/bar/baz/asdf/quux.HTML', '.html'],
  ['/a/b/', '/'],
  ['/a/b.js/', '.js'],
  ['.js', '.js'],
  ['C:\\temp\\myfile.html'],
  ['C:\\temp\\myfile.html', '.html'],
  ['C:'],
  ['C:\\'],
  ['C:foo'],
  ['\\\\server\\share'],
  ['\\\\server\\share\\'],
  ['\\\\server\\share\\a.txt', '.txt'],
  ['', '.txt'],
  ['', ''],
];

const joinCases = [
  [],
  [''],
  ['', ''],
  ['/foo', 'bar', 'baz/asdf', 'quux', '..'],
  ['foo', {}, 'bar'],
  ['/', 'a', '../b/'],
  ['//a', 'b'],
  ['a', '../..'],
  ['C:', 'a'],
  ['C:/', 'a'],
  ['C:\\', 'a', 'b\\..'],
  ['\\\\server', 'share', 'a'],
  ['\\\\server\\share', 'a'],
  ['/', '//a'],
];

const resolveCases = [
  [],
  [''],
  ['/foo/bar', './baz'],
  ['/foo/bar', '/tmp/file/'],
  ['wwwroot', 'static_files/png/', '../gif/image.gif'],
  ['a', '../..'],
  ['C:', 'foo'],
  ['C:foo'],
  ['C:\\foo'],
  ['/foo'],
  ['D:/bar', 'C:foo'],
  ['\\\\server\\share\\x'],
  ['\\\\server\\share', '..', 'y'],
];

const relativeCases = [
  ['/data/orandea/test/aaa', '/data/orandea/impl/bbb'],
  ['/a/b', '/a/b'],
  ['', ''],
  ['/a/b', '/a/b/c'],
  ['/a/b/c', '/a/b'],
  ['C:\\orandea\\test\\aaa', 'C:\\orandea\\impl\\bbb'],
  ['C:\\a\\b', 'D:\\a\\b'],
  ['c:\\a\\b', 'C:\\a\\B'],
  ['\\\\server\\share\\a', '\\\\server\\share\\b'],
  ['\\\\server\\share\\a', '\\\\server\\other\\b'],
  ['C:', 'C:\\a'],
];

const formatCases = [
  { root: '/ignored', dir: '/home/user/dir', base: 'file.txt' },
  { root: '/', base: 'file.txt', ext: 'ignored' },
  { root: '/', name: 'file', ext: '.txt' },
  { root: '/', name: 'file', ext: 'txt' },
  { dir: 'C:\\path\\dir', base: 'file.txt' },
  { root: 'C:\\', name: 'file', ext: '.txt' },
  { name: 'justname' },
  {},
];

const errorCases = [
  ['basename', [123]],
  ['basename', ['a', 123]],
  ['dirname', [null]],
  ['extname', [false]],
  ['format', [123]],
  ['format', [null]],
  ['format', [[]]],
  ['parse', ['__UNDEF__']],
  ['isAbsolute', [123]],
  ['join', ['a', 123]],
  ['normalize', [123]],
  ['relative', [123, 'a']],
  ['relative', ['a', 123]],
  ['resolve', ['a', 123]],
];

function decodeArgs(args) {
  return args.map((a) => (a === '__UNDEF__' ? undefined : a));
}

function callRow(flavour, method, args) {
  const api = path[flavour];
  try {
    return { flavour, method, args, result: api[method](...decodeArgs(args)) };
  } catch (e) {
    return {
      flavour,
      method,
      args,
      error: { code: e.code, name: e.name, message: e.message },
    };
  }
}

const rows = [];
for (const flavour of ['posix', 'win32']) {
  for (const input of singleInputs) {
    for (const method of ['dirname', 'extname', 'isAbsolute', 'normalize', 'parse', 'toNamespacedPath']) {
      rows.push(callRow(flavour, method, [input]));
    }
  }
  for (const args of basenameCases) rows.push(callRow(flavour, 'basename', args));
  for (const args of joinCases) rows.push(callRow(flavour, 'join', args));
  for (const args of resolveCases) rows.push(callRow(flavour, 'resolve', args));
  for (const args of relativeCases) rows.push(callRow(flavour, 'relative', args));
  for (const obj of formatCases) rows.push(callRow(flavour, 'format', [obj]));
  for (const [method, args] of errorCases) rows.push(callRow(flavour, method, args));
  rows.push(callRow(flavour, 'toNamespacedPath', [123]));
}

console.log(JSON.stringify({ cwd: process.cwd(), rows }, null, 2));
