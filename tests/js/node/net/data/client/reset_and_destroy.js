'use strict';
const net = require('net');
const socket = net.connect(Number(process.env.HALF), '127.0.0.1');
socket.resetAndDestroy();
console.log(socket.destroyed, socket.connecting);
socket.on('close', (hadError) => {
  console.log('close', hadError);
  finishSoon();
});
const idle = new net.Socket();
idle.on('error', (error) => console.log(error.code, error.message));
idle.resetAndDestroy();
function finishSoon() {
  const soon = net.connect(Number(process.env.ECHO), '127.0.0.1', () => {
    soon.write('bye');
    soon.destroySoon();
  });
  soon.on('finish', () => console.log('finish'));
  soon.on('close', () => console.log('soon closed', soon.bytesWritten));
}
