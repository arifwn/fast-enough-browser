'use strict';
const net = require('net');
const server = net.createServer({ allowHalfOpen: true }, (socket) => {
  let text = '';
  socket.setEncoding('utf8');
  socket.on('data', (chunk) => { text += chunk; });
  socket.on('end', () => {
    console.log('server end', text, socket.readyState);
    socket.end(`got ${text}`);
  });
  socket.on('close', () => server.close());
});
server.listen(0, () => {
  const socket = net.connect({ port: server.address().port,
                               allowHalfOpen: true });
  socket.setEncoding('utf8');
  socket.on('data', (text) => console.log(text));
  socket.on('end', () => console.log('client end'));
  socket.end('question');
});
