'use strict';
const net = require('net');
const server = net.createServer((socket) => socket.end('hi'));
server.listen(0, '127.0.0.1', () => {
  const { port } = server.address();
  const socket = net.connect({
    port,
    host: 'two.test',
    lookup(host, options, callback) {
      console.log(host, JSON.stringify(options));
      process.nextTick(callback, null, [
        { address: '::1', family: 6 },
        { address: '127.0.0.1', family: 4 },
      ]);
    },
  });
  socket.on('lookup', (error, address, family, host) => {
    console.log('lookup', error, address, family, host);
  });
  for (const name of ['connectionAttempt', 'connectionAttemptFailed']) {
    socket.on(name, (address, p, family, error) => {
      console.log(name, address, p === port, family, error && error.code);
    });
  }
  socket.on('connect', () => {
    console.log('connect', socket.remoteAddress,
                socket.autoSelectFamilyAttemptedAddresses
                  .map((text) => text.replace(`:${port}`, ':P')).join());
  });
  socket.resume();
  socket.on('close', () => {
    const one = net.connect({
      port, host: 'one.test', family: 4,
      lookup: (host, options, callback) => {
        console.log(JSON.stringify(options));
        process.nextTick(callback, null, '127.0.0.1', 4);
      },
    });
    one.resume();
    one.on('close', () => { server.close(); failures(); });
  });
});
function failures() {
  const give = (...result) => (host, options, callback) => {
    process.nextTick(callback, ...result);
  };
  const cases = [
    give(new Error('no such name')),
    give(null, [{ address: 'x', family: 4 }]),
    give(null, [{ address: '127.0.0.1', family: 7 }]),
    give(null, [{ address: '127.0.0.1', family: 4 }]),
    give(null, [{ address: '::1', family: 6 },
                { address: '127.0.0.1', family: 4 }]),
  ];
  const next = (i) => {
    if (i === cases.length) return;
    const socket = net.connect({ port: 1, host: 'a.test', lookup: cases[i] });
    socket.on('error', (error) => {
      console.log(error.constructor.name, error.code, error.message,
                  (error.errors || []).map((one) => one.message).join(';'));
    });
    socket.on('close', () => next(i + 1));
  };
  next(0);
}
