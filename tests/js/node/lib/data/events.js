// Differential test cases for Node's `events` module.
// Run with `node tests/js/node/lib/data/events.js > tests/js/node/lib/data/events.json`.
'use strict';

function runEventsCases(events) {
  const { EventEmitter } = events;
  const out = {};

  // 1. Exports and static properties
  out.exports = {
    sameEventEmitter: events === EventEmitter && EventEmitter.EventEmitter === EventEmitter,
    defaultMaxListeners: EventEmitter.defaultMaxListeners,
    captureRejections: EventEmitter.captureRejections,
    errorMonitorType: typeof EventEmitter.errorMonitor,
    errorMonitorKeyFor: String(Symbol.keyFor(EventEmitter.errorMonitor)),
    captureRejectionSymbolKeyFor: Symbol.keyFor(EventEmitter.captureRejectionSymbol),
  };

  // 2. Basic on/emit/off/once/prepend ordering and return values
  {
    const ee = new EventEmitter();
    const log = [];
    const f1 = function f1(a, b) { log.push(['f1', this === ee, a, b]); };
    const f2 = function f2(a, b) { log.push(['f2', this === ee, a, b]); };
    const f3 = function f3(a) { log.push(['f3', a]); };
    const f4 = function f4(a) { log.push(['f4', a]); };
    const emptyEmit = ee.emit('x', 1);
    const chain = ee.on('x', f1) === ee && ee.prependListener('x', f2) === ee;
    ee.once('x', f3);
    ee.prependOnceListener('x', f4);
    const has1 = ee.emit('x', 10, 20);
    const has2 = ee.emit('x', 30, 40);
    out.basicOrder = { emptyEmit, chain, has1, has2, log, remaining: ee.listenerCount('x') };
  }

  // 3. Removing a once wrapper by the original function
  {
    const ee = new EventEmitter();
    const calls = [];
    const orig = () => calls.push('orig');
    ee.once('a', orig);
    const rawLen1 = ee.rawListeners('a').length;
    const rawIsWrapper = ee.rawListeners('a')[0] !== orig && ee.rawListeners('a')[0].listener === orig;
    const unwrappedIsOrig = ee.listeners('a')[0] === orig;
    const countWithOrig = ee.listenerCount('a', orig);
    ee.off('a', orig);
    const countAfter = ee.listenerCount('a');
    ee.emit('a');
    out.onceRemoval = { rawLen1, rawIsWrapper, unwrappedIsOrig, countWithOrig, countAfter, calls };
  }

  // 4. Duplicate listener removal is LIFO
  {
    const ee = new EventEmitter();
    const calls = [];
    const a = () => calls.push('a');
    const b = () => calls.push('b');
    ee.on('ev', a).on('ev', b).on('ev', a);
    ee.off('ev', a);
    ee.emit('ev');
    out.duplicateOff = calls;
  }

  // 5. Mutation during emit does not affect current emit
  {
    const ee = new EventEmitter();
    const calls = [];
    const f2 = () => calls.push('f2');
    const f3 = () => calls.push('f3');
    const f1 = () => {
      calls.push('f1');
      ee.off('e', f2);
      ee.on('e', f3);
    };
    ee.on('e', f1).on('e', f2);
    ee.emit('e');
    ee.emit('e');
    out.mutateDuringEmit = calls;
  }

  // 6. Symbol events, eventNames, removeAllListeners
  {
    const ee = new EventEmitter();
    const s1 = Symbol('s1');
    const s2 = Symbol('s2');
    const remLog = [];
    ee.on('removeListener', (ev, fn) => remLog.push([typeof ev === 'symbol' ? ev.description : ev, fn.name]));
    function fnA() {}
    function fnB() {}
    function fnS1() {}
    ee.on('a', fnA).on('b', fnB).on(s1, fnS1).on(s2, fnB);
    const namesBefore = ee.eventNames().map((k) => (typeof k === 'symbol' ? `sym:${k.description}` : k));
    ee.removeAllListeners(undefined);
    const countAAfterUndef = ee.listenerCount('a');
    ee.removeAllListeners('a');
    const countAAfterNamed = ee.listenerCount('a');
    ee.removeAllListeners();
    const namesAfterAll = ee.eventNames();
    out.removeAll = { namesBefore, countAAfterUndef, countAAfterNamed, namesAfterAll, remLog };
  }

  // 7. newListener ordering and unwrapping
  {
    const ee = new EventEmitter();
    const log = [];
    function outer() { log.push('outer'); }
    function inner() { log.push('inner'); }
    ee.on('newListener', (ev, fn) => {
      log.push(['new', ev, fn.name]);
      if (ev === 'e' && fn === outer) {
        ee.on('e', inner);
      }
    });
    ee.once('e', outer);
    ee.emit('e');
    out.newListener = log;
  }

  // 8. error event and errorMonitor
  {
    const ee = new EventEmitter();
    const mon = [];
    ee.on(EventEmitter.errorMonitor, (err) => mon.push(err instanceof Error ? err.message : String(err)));
    const caught = [];
    for (const val of [undefined, 'boom', 42, null, new TypeError('bad')]) {
      try {
        ee.emit('error', val);
      } catch (e) {
        caught.push({
          code: e.code || null,
          name: e.name,
          message: e.message,
          hasContext: 'context' in e,
          context: e.context === undefined ? 'UNDEF' : e.context,
        });
      }
    }
    try {
      ee.emit('error');
    } catch (e) {
      caught.push({ code: e.code, name: e.name, message: e.message, context: e.context === undefined ? 'UNDEF' : e.context });
    }
    out.errors = { mon, caught };
  }

  // 9. maxListeners, defaultMaxListeners, module functions
  {
    const ee = new EventEmitter();
    const initial = ee.getMaxListeners();
    ee.setMaxListeners(3);
    const afterSet = ee.getMaxListeners();
    events.setMaxListeners(7, ee);
    const afterModSet = events.getMaxListeners(ee);
    const fn = () => {};
    ee.on('m', fn).once('m', fn);
    const modCount = events.listenerCount(ee, 'm');
    const modListeners = events.getEventListeners(ee, 'm').map((f) => f === fn);
    out.maxAndModule = { initial, afterSet, afterModSet, modCount, modListeners };
  }

  // 10. Subclassing: class extends and old-style
  {
    class Modern extends EventEmitter {
      constructor() {
        super();
        this.kind = 'modern';
      }
    }
    function Legacy() {
      EventEmitter.call(this);
      this.kind = 'legacy';
    }
    Object.setPrototypeOf(Legacy.prototype, EventEmitter.prototype);

    const m = new Modern();
    const l = new Legacy();
    let seen = 0;
    m.on('tick', (v) => { seen += v; });
    l.on('tick', (v) => { seen += v; });
    m.emit('tick', 2);
    l.emit('tick', 3);
    out.subclass = {
      mInst: m instanceof EventEmitter,
      lInst: l instanceof EventEmitter,
      seen,
    };
  }

  // 11. Argument and range validation errors
  {
    const ee = new EventEmitter();
    const errs = {};
    const capture = (label, fn) => {
      try {
        fn();
        errs[label] = null;
      } catch (e) {
        errs[label] = { code: e.code, name: e.name, message: e.message };
      }
    };
    capture('onInvalid', () => ee.on('a', 123));
    capture('offInvalid', () => ee.off('a', 'no'));
    capture('onceInvalid', () => ee.once('a', null));
    capture('setMaxNeg', () => ee.setMaxListeners(-1));
    capture('setMaxNaN', () => ee.setMaxListeners(NaN));
    capture('setMaxStr', () => ee.setMaxListeners('abc'));
    capture('defMaxNeg', () => { EventEmitter.defaultMaxListeners = -1; });
    capture('defMaxStr', () => { EventEmitter.defaultMaxListeners = 'x'; });
    capture('capRejStr', () => { EventEmitter.captureRejections = 'yes'; });
    capture('modSetMaxNeg', () => events.setMaxListeners(-1, ee));
    capture('modSetMaxObj', () => events.setMaxListeners(5, {}));
    capture('modGetEvObj', () => events.getEventListeners({}, 'a'));
    capture('modGetMaxObj', () => events.getMaxListeners({}));
    capture('modCountObj', () => events.listenerCount({}, 'a'));
    out.validationErrors = errs;
  }

  return out;
}

if (typeof require === 'function' && typeof module === 'object' && require.main === module) {
  console.log(JSON.stringify(runEventsCases(require('events')), null, 2));
}
