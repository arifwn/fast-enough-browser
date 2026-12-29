const net = require('net');
const server = net.createServer((s) => { s.setEncoding('utf8'); let t = ''; s.on('data', (d) => t += d); s.on('end', () => s.end(t.toUpperCase())); });
server.listen(0, '127.0.0.1', () => process.send({ port: server.address().port }));
process.on('message', (m) => { if (m === 'bye') server.close(() => process.disconnect()); });
