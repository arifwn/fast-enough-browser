// fork, spawn, net, stream/consumers and the Web Streams bridges together
// (wave 5's seams). Node 26.15.0's output is expected.txt.
import { fork, spawn } from 'child_process';
import net from 'net';
import { pipeline } from 'stream/promises';
import { text } from 'stream/consumers';
import { Readable, Duplex } from 'stream';
const out = [];
const child = fork('./child.js');
const { port } = await new Promise((r) => child.once('message', r));
// 1: a socket to the forked server.
const s = net.connect(port, '127.0.0.1'); s.end('hello'); out.push(['upper', await text(s)]);
// 2: spawn cat, socket -> child.stdin, child.stdout -> text.
const cat = spawn('cat');
const s2 = net.connect(port, '127.0.0.1'); s2.end('via cat');
const piped = pipeline(s2, cat.stdin);
out.push(['cat', await text(cat.stdout)]); await piped;
// 3: Readable.toWeb(child.stdout), cancelled early; process still exits.
const yes = spawn('sh', ['-c', 'for i in 1 2 3 4 5; do echo line$i; done']);
const reader = Readable.toWeb(yes.stdout).getReader();
const first = await reader.read(); out.push(['web first', new TextDecoder().decode(first.value).split('\n')[0]]);
await reader.cancel();
out.push(['yes exit', await new Promise((r) => yes.on('close', (c) => r(c)))]);
// 4: Duplex.toWeb(socket).
const s3 = net.connect(port, '127.0.0.1');
await new Promise((r) => s3.once('connect', r));
const { readable, writable } = Duplex.toWeb(s3);
const w = writable.getWriter(); await w.write(new TextEncoder().encode('web side')); await w.close();
let got = ''; for await (const c of readable) got += new TextDecoder().decode(c); out.push(['duplex web', got]);
child.send('bye');
out.push(['child exit', await new Promise((r) => child.on('exit', (c) => r(c)))]);
console.log(JSON.stringify(out));
