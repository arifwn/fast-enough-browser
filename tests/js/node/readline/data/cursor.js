// Iteration, the cursor functions and readline/promises' Readline.
const readline=require('readline'); const {PassThrough}=require('stream');
(async()=>{
let i=new PassThrough(); let rl=readline.createInterface({input:i}); i.write('1\n2\n'); await new Promise(r=>setTimeout(r,20)); setTimeout(()=>{i.end('3\n')},10); for await (const l of rl) console.log('late',l);
i=new PassThrough(); rl=readline.createInterface({input:i}); setTimeout(()=>i.write('a\nb\nc\n'),5); for await (const l of rl) { console.log(l); break } console.log(rl.closed, rl.listenerCount('line'), i.listenerCount('data'), i.isPaused());
rl=readline.createInterface({input:i=new PassThrough()}); const it=rl[Symbol.asyncIterator](); console.log(it===rl[Symbol.asyncIterator](), Object.prototype.toString.call(it)); i.end('x\n'); console.log(await it.next(), await it.next(), await it.next());
i=new PassThrough(); rl=readline.createInterface({input:i}); setTimeout(()=>i.destroy(new Error('bad')),5); rl.on('error',e=>console.log('rl error',e.message)); try { for await (const l of rl); console.log('ended') } catch(e) { console.log('threw', e.message) }
i=new PassThrough(); rl=readline.createInterface({input:i}); rl.on('line',l=>{console.log('got',l); rl.close()}); i.write('q\nr\ns\n'); 
await new Promise(r=>setTimeout(r,20));
i=new PassThrough(); const o=new PassThrough(); let w=''; o.on('data',c=>w+=c); rl=readline.createInterface({input:i, output:o, terminal:false}); const ac=new AbortController(); rl.question('a? ',{signal:ac.signal},()=>{}); ac.abort(); console.log(JSON.stringify(w), rl.getPrompt()); rl.close();
const util=require('util'); rl=readline.createInterface({input:i=new PassThrough()}); const q=util.promisify(rl.question).call(rl,'?'); i.write('pp\n'); console.log(await q);
const p=require('readline/promises'); o.removeAllListeners('data'); w=''; o.on('data',c=>w+=c);
const R=new p.Readline(o); R.cursorTo(1).moveCursor(2,3).clearLine(0).clearScreenDown(); console.log(JSON.stringify(w)); await R.commit(); console.log(JSON.stringify(w)); w=''; R.cursorTo(1,2).rollback(); await R.commit(); console.log(JSON.stringify(w));
const A=new p.Readline(o,{autoCommit:true}); A.clearLine(-1); A.clearLine(1); console.log(JSON.stringify(w));
for (const f of [()=>new p.Readline(1), ()=>R.cursorTo(1.5), ()=>R.cursorTo('a'), ()=>R.clearLine(2), ()=>R.moveCursor(1), ()=>new p.Readline(o,{autoCommit:1})]) try{f();console.log('ok')}catch(e){console.log(e.code,e.message)}
w=''; for (const f of [()=>readline.clearLine(o,0), ()=>readline.cursorTo(o,NaN), ()=>readline.cursorTo(o,1,2), ()=>readline.cursorTo(o,undefined,2), ()=>readline.cursorTo(o,3), ()=>readline.cursorTo(o,'a'), ()=>readline.moveCursor(o,-1,2), ()=>readline.moveCursor(o,0,0), ()=>readline.clearScreenDown(null), ()=>readline.clearScreenDown(o,5), ()=>readline.cursorTo(null,1)]) try{console.log(f())}catch(e){console.log(e.code,e.message)}
console.log(JSON.stringify(w));
})();
