'use strict';
const net = require('net');
const server = net.createServer((socket) => socket.end('hello'));
server.listen(0, 'localhost', () => {
  const { port } = server.address();
  console.log(server.address().address);
  const socket = net.connect(port, 'localhost');
  socket.on('lookup', (...values) => console.log('lookup', JSON.stringify(values)));
  socket.on('connect', () => console.log('connect', socket.remoteAddress));
  socket.setEncoding('utf8');
  socket.on('data', (text) => console.log(text));
  socket.on('close', () => {
    const plain = net.connect({ port, host: 'localhost',
                                autoSelectFamily: false });
    plain.on('lookup', (...values) => console.log(JSON.stringify(values)));
    plain.resume();
    plain.on('close', () => server.close());
  });
});
