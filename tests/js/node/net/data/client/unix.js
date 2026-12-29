'use strict';
const net = require('net');
const socket = net.connect(process.env.UNIX, () => {
  console.log('connected', JSON.stringify(socket.address()),
              socket.remoteAddress, socket.localPort);
  socket.setNoDelay().setKeepAlive(true, 1000);
  socket.end('over a pipe');
});
socket.on('data', (chunk) => console.log(String(chunk)));
socket.on('close', (hadError) => console.log('close', hadError));
