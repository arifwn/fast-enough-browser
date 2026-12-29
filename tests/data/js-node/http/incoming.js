'use strict';
const { IncomingMessage } = require('http');
const { Duplex } = require('stream');
const socket = new Duplex({ read() {}, write(c, e, cb) { cb(); } });
const message = new IncomingMessage(socket);
message._addHeaderLines([
  'Host', 'a', 'host', 'b', 'Set-Cookie', 'x=1', 'set-cookie', 'y=2',
  'Cookie', 'a=1', 'COOKIE', 'b=2', 'X-Y', '1', 'x-y', '2',
  'Content-Length', '3', 'content-length', '4', 'Accept', 'a', 'Accept', 'b',
], 24);
console.log(message.headers, message.headersDistinct);
console.log(message.rawHeaders.length, message.trailers, message.complete);
message.complete = true;
message._addHeaderLines(['T', '1', 't', '2'], 4);
console.log(message.trailers, message.trailersDistinct, message.rawTrailers);
message.joinDuplicateHeaders = true;
const joined = new IncomingMessage(socket);
joined.joinDuplicateHeaders = true;
joined._addHeaderLines(['Host', 'a', 'Host', 'b'], 4);
console.log(joined.headers.host, joined.method, joined.statusCode, joined.url);
let got = '';
joined.setEncoding('utf8');
joined.on('data', (d) => { got += d; });
joined.on('end', () => console.log('end', got, joined.complete));
joined.push('bo');
joined.push('dy');
joined.push(null);
