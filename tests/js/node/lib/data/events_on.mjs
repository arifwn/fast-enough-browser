// Generates events_on.json: node tests/js/node/lib/data/events_on.mjs > tests/js/node/lib/data/events_on.json
import { on, EventEmitter } from 'events';
const log = [];
{
  const ee = new EventEmitter();
  setTimeout(() => { ee.emit('x', 1, 2); ee.emit('x', 3); ee.emit('end'); ee.emit('x', 4); }, 1);
  for await (const args of on(ee, 'x', { close: ['end'] })) log.push(['a', args]);
  log.push(['a-done', ee.listenerCount('x'), ee.listenerCount('error')]);
}
{
  const ee = new EventEmitter();
  setTimeout(() => { ee.emit('x', 1); ee.emit('error', new Error('boom')); }, 1);
  try { for await (const args of on(ee, 'x')) log.push(['b', args]); } catch (e) { log.push(['b-err', e.message]); }
}
{
  const ee = new EventEmitter();
  const ac = new AbortController();
  setTimeout(() => { ee.emit('x', 1); ac.abort('why'); }, 1);
  try { for await (const args of on(ee, 'x', { signal: ac.signal })) log.push(['c', args]); } catch (e) { log.push(['c-err', e.name, e.code, e.cause]); }
}
{
  const ee = new EventEmitter();
  const it = on(ee, 'x');
  ee.emit('x', 'q');
  log.push(['d', await it.next(), await it.return(), await it.next(), ee.listenerCount('x')]);
  log.push(['proto', typeof it[Symbol.asyncIterator], Object.keys(it)]);
}
{
  const et = new EventTarget();
  setTimeout(() => { et.dispatchEvent(new Event('y')); }, 1);
  for await (const [ev] of on(et, 'y')) { log.push(['e', ev.type]); break; }
}
try { on({}, 'x'); } catch (e) { log.push(['f', e.code]); }
try { const ac = new AbortController(); ac.abort(); on(new EventEmitter(), 'x', { signal: ac.signal }); } catch (e) { log.push(['g', e.name]); }
console.log(JSON.stringify(log));
