'use strict';
const net = require('net');
let served = 0;
let ended = 0;
const server = net.createServer((socket) => {
  served++;
  socket.pipe(socket);
});
server.on('close', () => console.log('server closed', served));
server.listen(0, '127.0.0.1', () => {
  const { port } = server.address();
  let good = 0;
  for (let i = 0; i < 50; i++) {
    const sent = `client ${i} `.repeat(2000);
    let text = '';
    const socket = net.connect(port, '127.0.0.1', () => socket.end(sent));
    socket.setEncoding('utf8');
    socket.on('data', (chunk) => { text += chunk; });
    socket.on('close', () => {
      if (text === sent) good++;
      if (++ended === 50) {
        console.log('clients', good);
        server.close();
      }
    });
  }
});
