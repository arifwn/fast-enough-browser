'use strict';
const net = require('net');
const sockets = [];
const server = net.createServer((socket) => {
  sockets.push(socket);
  console.log('connection', sockets.length);
  if (sockets.length === 1) third(2);
});
server.maxConnections = 1;
server.on('drop', (data) => {
  console.log('drop', JSON.stringify(Object.keys(data)), data.remoteFamily);
});
function third(n) {
  const socket = net.connect(server.address().port, '127.0.0.1');
  socket.on('error', (error) => console.log('error', error.code));
  socket.on('end', () => console.log('dropped client ended'));
  socket.on('close', () => {
    sockets[0].destroy();
    server.close(() => console.log('closed'));
  });
}
server.listen(0, '127.0.0.1', () => {
  const first = net.connect(server.address().port, '127.0.0.1');
  first.resume();
});
