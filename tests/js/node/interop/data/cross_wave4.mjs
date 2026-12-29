// URL, fs, streams, child_process and abort signals together (wave 4's seams).
// Run in a directory holding f.txt ('hello\n') and dep.cjs; Node 26.15.0's
// output is cross_wave4.txt.
import fs from 'fs';
import { createRequire } from 'module';
import { execFile } from 'child_process';
import { pipeline } from 'stream/promises';
const out = [];
const u = new URL('./f.txt', import.meta.url);
const run = async (name, f) => { try { out.push([name, await f()]); } catch (e) { out.push([name, 'ERR', e.name, e.code]); } };
await run('readFileSync', () => fs.readFileSync(u, 'utf8'));
await run('existsSync', () => fs.existsSync(u));
await run('readFile cb', () => new Promise((res, rej) => fs.readFile(u, 'utf8', (e, d) => e ? rej(e) : res(d))));
await run('promises', () => fs.promises.readFile(u, 'utf8'));
await run('stream', async () => { let s = ''; for await (const c of fs.createReadStream(u, 'utf8')) s += c; return s; });
await run('pipeline', async () => { await pipeline(fs.createReadStream(u), fs.createWriteStream(new URL('./g.txt', import.meta.url))); return fs.readFileSync('g.txt', 'utf8'); });
await run('createRequire', () => createRequire(new URL('./x.mjs', import.meta.url))('./dep.cjs'));
await run('http url', () => fs.readFileSync(new URL('http://x/')));
await run('statSync url', () => fs.statSync(u).size);
await run('abort promises', () => { const ac = new AbortController(); const p = fs.promises.readFile(u, { signal: ac.signal }); ac.abort(); return p; });
await run('aborted before', () => fs.promises.readFile(u, { signal: AbortSignal.abort() }));
await run('abort execFile', () => new Promise((res, rej) => { const ac = new AbortController(); execFile('sleep', ['5'], { signal: ac.signal }, (e) => e ? rej(e) : res('done')); ac.abort(); }));
await run('abort stream', () => new Promise((res, rej) => { const ac = new AbortController(); const s = fs.createReadStream(u, { signal: ac.signal }); s.on('error', rej); s.on('close', () => res('closed')); ac.abort(); }));
await run('fileURLToPath', async () => (await import('url')).fileURLToPath(u).endsWith('/f.txt'));
await run('timeout signal', () => fs.promises.readFile(u, { signal: AbortSignal.timeout(1000) }).then(String));
console.log(JSON.stringify(out));
const more = [];
const r2 = async (name, f) => { try { more.push([name, await f()]); } catch (e) { more.push([name, 'ERR', e.name, e.code, e.cause]); } };
await r2('exec abort', () => new Promise((res, rej) => { const ac = new AbortController(); const c = execFile('sh', ['-c', 'sleep 5'], { signal: ac.signal }, (e, so, se) => e ? rej(Object.assign(e, { extra: [so, se, c.killed] })) : res('done')); ac.abort('stop'); }));
await r2('exec pre-aborted', () => new Promise((res, rej) => { const c = execFile('sleep', ['5'], { signal: AbortSignal.abort('pre') }, (e) => e ? rej(e) : res('done')); }));
await r2('exec buffer enc', () => new Promise((res) => { const ac = new AbortController(); execFile('sleep', ['5'], { signal: ac.signal, encoding: 'buffer' }, (e, so) => res([e.name, Buffer.isBuffer(so), so.length])); ac.abort(); }));
await r2('exec ok with signal', () => new Promise((res, rej) => { execFile('echo', ['hi'], { signal: new AbortController().signal }, (e, so) => e ? rej(e) : res(so)); }));
await r2('exec events', () => new Promise((res) => { const ac = new AbortController(); const ev = []; const c = execFile('sleep', ['5'], { signal: ac.signal }, () => ev.push('cb')); c.on('error', (e) => ev.push('error:' + e.name)); c.on('exit', (code, sig) => ev.push('exit:' + code + ':' + sig)); c.on('close', () => { ev.push('close'); res(ev); }); ac.abort(); }));
await r2('bad signal', () => execFile('echo', [], { signal: 'x' }));
await r2('readFile cb abort', () => new Promise((res, rej) => { const ac = new AbortController(); fs.readFile(u, { signal: ac.signal }, (e, d) => e ? rej(e) : res(String(d))); ac.abort('cb'); }));
await r2('readFile bad signal', () => fs.promises.readFile(u, { signal: 1 }));
await r2('writeFile abort', () => { const ac = new AbortController(); const p = fs.promises.writeFile(new URL('./w.txt', import.meta.url), 'x', { signal: ac.signal }); ac.abort(); return p; });
console.log(JSON.stringify(more));
