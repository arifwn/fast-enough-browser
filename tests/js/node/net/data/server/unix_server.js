'use strict';
const net = require('net');
const fs = require('fs');
const path = `${process.env.DIR}/server.sock`;
const server = net.createServer((socket) => {
  console.log('connection', JSON.stringify(socket.address()),
              socket.remoteAddress, socket.readyState);
  socket.end('from the server');
});
server.listen(path, () => {
  console.log(server.address() === path, fs.statSync(path).isSocket());
  const again = net.createServer();
  again.on('error', (error) => {
    console.log(error.code, error.message.replace(path, 'PATH'), error.port);
    const socket = net.connect(path);
    socket.setEncoding('utf8');
    socket.on('data', (text) => console.log(text));
    socket.on('close', () => server.close(() => {
      console.log('removed', !fs.existsSync(path));
    }));
  });
  again.listen(path);
});
fs.writeFileSync(`${process.env.DIR}/stale`, '');
net.createServer().on('error', (error) => console.log('stale', error.code))
  .listen(`${process.env.DIR}/stale`);
