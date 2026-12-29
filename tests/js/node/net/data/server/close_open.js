'use strict';
const net = require('net');
let accepted;
const server = net.createServer((socket) => {
  accepted = socket;
  server.getConnections((error, count) => console.log('count', error, count));
  server.close(() => console.log('close callback'));
  console.log('listening', server.listening, server.address());
  setTimeout(() => {
    console.log('ending');
    accepted.end('bye');
  }, 50);
});
server.on('close', () => console.log('close event'));
server.listen(0, () => {
  const { address, family } = server.address();
  console.log(address, family, server.listening);
  const socket = net.connect(server.address().port, '127.0.0.1');
  socket.on('data', (chunk) => console.log('client got', String(chunk)));
  socket.on('connect', () => {});
});
process.on('exit', () => {
  server.close((error) => console.log('not here'));
  console.log('exit');
});
