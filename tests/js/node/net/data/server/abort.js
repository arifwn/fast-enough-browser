'use strict';
const net = require('net');
const controller = new AbortController();
const server = net.createServer();
server.on('close', () => console.log('server closed', server.listening));
server.listen({ port: 0, signal: controller.signal }, () => {
  const socket = net.connect({ port: server.address().port,
                               signal: controller.signal });
  socket.on('error', (error) => console.log(error.name, error.code));
  socket.on('close', () => console.log('socket closed'));
  controller.abort();
});
server.on('connection', (socket) => socket.destroy());
