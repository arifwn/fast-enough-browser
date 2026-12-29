'use strict';
const net = require('net');
const forms = [
  (s, done) => s.listen(done),
  (s, done) => s.listen(0, done),
  (s, done) => s.listen(0, '127.0.0.1', 10, done),
  (s, done) => s.listen(0, 10, done),
  (s, done) => s.listen({ port: 0, host: '127.0.0.1' }, done),
  (s, done) => s.listen({ port: 0, ipv6Only: false, exclusive: true }, done),
  (s, done) => s.listen(`${process.env.DIR}/forms`, done),
  (s, done) => s.listen({ path: `${process.env.DIR}/forms`, backlog: 5 }, done),
];
const fs = require('fs');
function next(i) {
  if (i === forms.length) return;
  const server = new net.Server();
  forms[i](server, () => {
    const address = server.address();
    if (typeof address === 'string') {
      console.log(i, address.endsWith('/forms'), fs.existsSync(address));
    } else {
      console.log(i, address.address, address.family, address.port > 0);
    }
    server.close(() => {
      if (typeof address === 'string') console.log(fs.existsSync(address));
      next(i + 1);
    });
  });
  console.log('listening', server.listening);
}
next(0);
