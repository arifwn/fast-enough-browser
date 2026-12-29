// Lines, questions, prompts and errors, without a terminal.
const readline=require('readline'); const {PassThrough}=require('stream');
function run(name, chunks, opts={}) {
  return new Promise(res=>{ const input=new PassThrough(); const rl=readline.createInterface({input, ...opts}); const lines=[];
    rl.on('line',l=>lines.push(l)); rl.on('close',()=>{console.log(name, JSON.stringify(lines)); res()});
    let i=0; const step=()=>{ if(i<chunks.length){input.write(chunks[i++]); setTimeout(step, chunks.delay||5)} else input.end() }; step(); });
}
(async()=>{
await run('a', ['a\nb\r\nc\rd\n\ne']);
await run('b', ['a\r','\nb']);
await run('b2', Object.assign(['a\r','\nb'],{delay:200}));
await run('b3', Object.assign(['a\r','\nb'],{delay:200}), {crlfDelay:Infinity});
await run('c', ['x\u2028y\u2029z']);
await run('d', [Buffer.from([0xc3]), Buffer.from([0xa9, 0x0a, 0xe2])]);
await run('e', ['', 'ab', 'cd\n', '']);
await run('f', ['\n\n']);
const rl=readline.createInterface({input:new PassThrough()});
console.log(rl.terminal, rl.line, rl.cursor, rl.getPrompt(), rl.history);
console.log(Object.keys(readline).sort());
rl.on('close',()=>console.log('close')); rl.close(); rl.close(); console.log(rl.closed);
try{rl.question('q',()=>{})}catch(e){console.log(e.code,e.message,e.constructor.name)}
for (const f of ['prompt','pause','resume','write']) { try{rl[f]('x'); console.log(f,'ok')}catch(e){console.log(f,e.code,e.message)} }
const out=new PassThrough(); let o=''; out.on('data',c=>o+=c);
const r2=readline.createInterface({input:new PassThrough(), output:out, prompt:'P> '});
r2.prompt(); r2.setPrompt('Q> '); console.log(r2.getPrompt()); r2.prompt(); r2.on('line',l=>console.log('line',l));
r2.question('name? ', a=>console.log('answer',a)); r2.question('other? ', a=>console.log('never',a)); r2.write('bob\n'); r2.write('carl\n'); console.log(JSON.stringify(o));
const ac=new AbortController(); r2.question('abort? ', {signal:ac.signal}, a=>console.log('aborted answer',a)); ac.abort(); r2.write('zed\n'); r2.close();
const r3=readline.createInterface({input:new PassThrough()}); const s=AbortSignal.abort(); r3.question('x', {signal:s}, ()=>console.log('no')); r3.write('l\n'); r3.close();
const p=require('readline/promises'); const i4=new PassThrough(); const r4=p.createInterface({input:i4});
console.log(Object.keys(p).sort(), r4.constructor.name, r4 instanceof readline.Interface);
const q=r4.question('?'); r4.write('yes\n'); console.log(await q);
try{await r4.question('?',{signal:AbortSignal.abort()})}catch(e){console.log(e.name,e.code,e.message)}
const ac2=new AbortController(); const q2=r4.question('?',{signal:ac2.signal}); ac2.abort('why'); try{await q2}catch(e){console.log(e.name,e.code,e.message,e.cause)}
const q3=r4.question('?'); r4.close(); try{await Promise.race([q3, new Promise(r=>setTimeout(r,50,'pending'))]).then(v=>console.log(v))}catch(e){console.log(e.name,e.code,e.message)}
try{await r4.question('?')}catch(e){console.log(e.name,e.code,e.message)}
const i5=new PassThrough(); const r5=readline.createInterface({input:i5}); i5.end('1\n2\n3\n'); for await (const l of r5) console.log('it',l); console.log('done', r5.closed);
const r6=readline.createInterface({input:new PassThrough()}); r6[Symbol.dispose ?? Symbol.for("nodejs.dispose")](); console.log(r6.closed);
const ac3=new AbortController(); const r7=readline.createInterface({input:new PassThrough(), signal:ac3.signal}); r7.on('close',()=>console.log('r7 close')); ac3.abort();
for (const bad of [{}, {input:new PassThrough(), completer:1}, {input:new PassThrough(), history:1}, {input:new PassThrough(), historySize:-1}, {input:new PassThrough(), historySize:'a'}, {input:new PassThrough(), crlfDelay:1}]) { try{readline.createInterface(bad); console.log('ok')}catch(e){console.log(e.code,e.message)} }
try{ r7.question('a') }catch(e){console.log(e.code,e.message)}
const r8=readline.createInterface(new PassThrough(), new PassThrough()); console.log(r8.terminal, r8.crlfDelay, r8.historySize, r8.removeHistoryDuplicates, r8.escapeCodeTimeout, r8.tabSize);
})();
