// Printed by Node 26.15.0 into channels.out: node channels.js > channels.out
'use strict';
const d = require('diagnostics_channel');
const log = (...items) => console.log(...items);
const code = (fn) => { try { log(fn()); } catch (e) { log(e.code ?? e.message, e.code && e.message); } };
const c = d.channel('a');
log(c === d.channel('a'), c.name, c.hasSubscribers, d.hasSubscribers('a'), d.hasSubscribers('none'));
const one = (data, name) => { log('one', data, name); c.unsubscribe(two); };
const two = (data, name) => log('two', data, name);
d.subscribe('a', one);
c.subscribe(two);
c.publish({ x: 1 });
c.publish({ x: 2 });
log(d.unsubscribe('a', one), d.unsubscribe('a', one), c.hasSubscribers);
const s = Symbol('s');
d.subscribe(s, (data, name) => log(data, name === s));
d.channel(s).publish('symbol');
code(() => d.channel(1));
code(() => c.subscribe(1));
code(() => d.tracingChannel(3));
const dispose = Symbol.dispose ?? Symbol.for('nodejs.dispose');
const store = { withScope(value) { log('store in', value); return { [dispose]() { log('store out'); } }; } };
c.bindStore(store, (data) => data.y);
log(c.hasSubscribers, c.runStores({ y: 5 }, function (a) { return [this.t, a]; }, { t: 1 }, 2), c.unbindStore(store), c.unbindStore(store));

const t = d.tracingChannel('work');
log(t.hasSubscribers, t.start.name, t.traceSync((a, b) => a + b, {}, null, 1, 2));
const seen = {};
for (const event of ['start', 'end', 'asyncStart', 'asyncEnd', 'error']) {
  seen[event] = (context) => log(event, { ...context, error: context.error?.message });
}
t.subscribe(seen);
log(t.traceSync((a, b) => a + b, { id: 1 }, null, 1, 2));
code(() => t.traceSync(() => { throw new Error('bad'); }, { id: 2 }));
code(() => t.traceCallback(() => {}, 0, {}, null, 1));
t.traceCallback((v, cb) => setImmediate(cb, null, v), -1, { id: 3 }, null, 7, (e, v) => {
  log('callback', e, v);
  t.tracePromise(async (v) => v, { id: 4 }, null, 8).then((v) => {
    log('promise', v);
    return t.tracePromise(async () => { throw new Error('no'); }, { id: 5 });
  }).catch((e) => {
    log('rejected', e.message, t.unsubscribe(seen), t.unsubscribe(seen), t.hasSubscribers);
    process.on('uncaughtException', (e) => log('uncaught', e.message));
    c.subscribe(() => { throw new Error('listener'); });
    c.subscribe(() => log('still called'));
    c.publish(1);
    log('published');
  });
});
