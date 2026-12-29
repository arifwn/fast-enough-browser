'use strict';
const net = require('net');
const server = net.createServer({ pauseOnConnect: true }, (socket) => {
  console.log('paused', socket.isPaused(), socket.readableFlowing);
  let text = '';
  socket.on('data', (chunk) => { text += chunk; });
  setTimeout(() => {
    console.log('before resume', JSON.stringify(text), socket.bytesRead);
    socket.resume();
  }, 50);
  socket.on('end', () => {
    console.log('end', text);
    server.close();
  });
});
server.listen(0, '127.0.0.1', () => {
  net.connect(server.address().port, '127.0.0.1').end('held back');
});
