// What request() and the header functions refuse, with Node's errors.
'use strict';
const http = require('http');

function show(name, call) {
  try {
    const result = call();
    console.log(name, 'ok', result === undefined ? '' : String(result));
    result?.destroy?.();
    result?.on?.('error', () => {});
  } catch (error) {
    console.log(name, error.name, error.code, error.message);
  }
}

show('method', () => http.request({ method: 'GE T' }));
show('method type', () => http.request({ method: 5 }));
show('path', () => http.request({ path: '/a b' }));
show('protocol', () => http.request('ftp://x/'));
show('https', () => http.request('https://x/'));
show('url', () => http.request('not a url'));
show('host', () => http.request({ host: 5 }));
show('hostname', () => http.request({ hostname: {} }));
show('agent', () => http.request({ agent: {} }));
show('timeout', () => http.request({ timeout: -1 }));
show('timeout type', () => http.request({ timeout: '1' }));
show('header crlf', () => http.request({ headers: { a: 'b\r\nc: d' } }));
show('header lf', () => http.request({ headers: { a: 'b\n' } }));
show('header name', () => http.request({ headers: { 'a b': '1' } }));
show('header name lf', () => http.request({ headers: { 'a\n': '1' } }));
show('header list', () => http.request({ headers: ['a', 'x\r'] }));
show('header odd', () => http.request({ headers: ['a'] }));
show('header undefined', () => http.request({ headers: { a: undefined } }));
show('auth', () => http.request({ auth: 'a\r\nb:c', port: 1 }));
show('trailer', () => {
  const req = http.request({
    method: 'POST', headers: { 'content-length': 1, trailer: 'x' },
  });
  req.on('error', () => {});
  try {
    req.end('a');
  } finally {
    req.destroy();
  }
});
for (const [name, value] of [['', 'a'], [1, 'a'], ['a', 'é'], ['a', 'Ā'],
                             ['a', 5], ['a', null]]) {
  show(`validate ${name} ${value}`, () => {
    http.validateHeaderName(name);
    http.validateHeaderValue(name, value);
  });
}
show('name label', () => http.validateHeaderName('a b', 'Thing'));
console.log(http.METHODS.length, http.METHODS.slice(0, 4));
console.log(Object.keys(http.STATUS_CODES).length, http.STATUS_CODES[418],
            http.STATUS_CODES[200]);
console.log(http.maxHeaderSize, typeof http.globalAgent, typeof http.get);
