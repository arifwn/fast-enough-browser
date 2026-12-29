'use strict';
const net = require('net');
const socket = net.connect(Number(process.env.SPLIT), '127.0.0.1');
socket.setEncoding('utf8');
socket.on('data', (text) => console.log(JSON.stringify(text)));
socket.once('data', () => socket.write('.'));
socket.on('end', () => console.log('end'));
