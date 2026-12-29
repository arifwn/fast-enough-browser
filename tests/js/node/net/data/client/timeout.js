'use strict';
const net = require('net');
const socket = net.connect(Number(process.env.SILENT), '127.0.0.1');
const started = Date.now();
socket.setTimeout(100, () => console.log('callback'));
socket.on('timeout', () => {
  console.log('timeout', Date.now() - started >= 90, socket.timeout,
              socket.destroyed);
  socket.setTimeout(0);
  console.log(socket.timeout, socket.listenerCount('timeout'));
  socket.destroy();
  socket.setTimeout(10);
  console.log(socket.timeout);
});
socket.on('close', (hadError) => console.log('close', hadError));
for (const bad of ['1', -1, NaN, Infinity]) {
  try {
    socket.setTimeout(bad);
  } catch (error) {
    console.log(error.code, error.message);
  }
}
socket.setTimeout(100);
