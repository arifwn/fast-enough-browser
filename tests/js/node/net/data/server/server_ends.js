'use strict';
const net = require('net');
const events = [];
const seen = [];
const server = net.createServer({ allowHalfOpen: false }, (socket) => {
  socket.setEncoding('utf8');
  socket.on('data', (text) => events.push(`server data ${text}`));
  socket.on('end', () => events.push('server end'));
  socket.on('finish', () => events.push('server finish'));
  socket.on('close', (hadError) => {
    events.push(`server close ${hadError}`);
    server.close();
  });
  socket.end('the answer');
});
server.listen(0, '127.0.0.1', () => {
  const socket = net.connect(server.address().port, '127.0.0.1');
  socket.setEncoding('utf8');
  socket.on('data', (text) => seen.push(`client data ${text}`));
  socket.on('end', () => seen.push(`client end ${socket.writableEnded}`));
  socket.on('close', () => seen.push('client close'));
});
// The two sockets close in either order, so each side is told by itself.
process.on('exit', () => console.log([...seen, ...events].join('\n')));
