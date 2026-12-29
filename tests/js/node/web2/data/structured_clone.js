// Differential test cases for global `structuredClone`.
// Run with `node tests/js/node/web2/data/structured_clone.js > tests/js/node/web2/data/structured_clone.json`.
'use strict';

function cap(fn) {
  try {
    return { ok: fn() };
  } catch (e) {
    return {
      err: true,
      name: e.name,
      code: e.code || null,
      isDom: e instanceof DOMException,
      message: e.message,
    };
  }
}

function runStructuredCloneCases() {
  const out = {};

  // 1. Primitives
  out.primitives = [
    undefined, null, true, false, 0, -0, 42, 3.14, NaN, Infinity, -Infinity,
    12345678901234567890n, '', 'hello',
  ].map((v) => {
    const c = structuredClone(v);
    if (typeof c === 'bigint') return ['bigint', String(c)];
    if (typeof c === 'number' && Number.isNaN(c)) return ['NaN'];
    if (Object.is(c, -0)) return ['-0'];
    if (c === Infinity) return ['Inf'];
    if (c === -Infinity) return ['-Inf'];
    if (c === undefined) return ['undef'];
    return [typeof c, c];
  });

  // 2. Boxed primitives, Date, RegExp
  const bBool = new Boolean(true);
  const bNum = new Number(42.5);
  const bStr = new String('abc');
  bStr.ignoredProp = 1;
  const bBig = Object(99n);
  const dt = new Date(1700000000000);
  const re = /foo\d+/gim;
  re.lastIndex = 3;
  re.ignoredProp = 2;

  const cBool = structuredClone(bBool);
  const cNum = structuredClone(bNum);
  const cStr = structuredClone(bStr);
  const cBig = structuredClone(bBig);
  const cDt = structuredClone(dt);
  const cRe = structuredClone(re);

  out.wrappersAndBuiltins = {
    bool: [cBool instanceof Boolean, cBool !== bBool, cBool.valueOf()],
    num: [cNum instanceof Number, cNum !== bNum, cNum.valueOf()],
    str: [cStr instanceof String, cStr !== bStr, cStr.valueOf(), 'ignoredProp' in cStr],
    big: [cBig instanceof BigInt, cBig !== bBig, String(cBig.valueOf())],
    date: [cDt instanceof Date, cDt !== dt, cDt.getTime()],
    re: [cRe instanceof RegExp, cRe !== re, cRe.source, cRe.flags, cRe.lastIndex, 'ignoredProp' in cRe],
  };

  // 3. ArrayBuffer, TypedArrays, DataView, shared buffer, transfer, resizable
  const ab = new ArrayBuffer(8);
  const u8 = new Uint8Array(ab);
  u8.set([10, 20, 30, 40, 50, 60, 70, 80]);
  const u16 = new Uint16Array(ab, 2, 2);
  const dv = new DataView(ab, 4, 4);
  const pair = structuredClone([u8, u16, dv]);
  u8[0] = 99;
  out.viewsClone = {
    shared: pair[0].buffer === pair[1].buffer && pair[1].buffer === pair[2].buffer,
    notOrig: pair[0].buffer !== ab,
    u8_0: pair[0][0],
    u16_0: pair[1][0],
    dv_0: pair[2].getUint8(0),
  };

  const abXfer = new ArrayBuffer(4);
  const u8Xfer = new Uint8Array(abXfer);
  u8Xfer.set([1, 2, 3, 4]);
  const xferd = structuredClone(u8Xfer, { transfer: [abXfer] });
  out.transfer = {
    origDetached: abXfer.byteLength === 0,
    clonedBytes: [...xferd],
  };

  const rab = new ArrayBuffer(4, { maxByteLength: 8 });
  new Uint8Array(rab)[2] = 77;
  const crab = structuredClone(rab);
  out.resizable = {
    byteLength: crab.byteLength,
    maxByteLength: crab.maxByteLength,
    resizable: crab.resizable,
    val: new Uint8Array(crab)[2],
  };

  // 4. Map, Set, Array (holes & extra), plain objects, class instances, getters, cycles
  const map = new Map();
  map.set('a', 1);
  map.set(map, 'self');
  const cmap = structuredClone(map);

  const set = new Set();
  set.add(10);
  set.add(set);
  const cset = structuredClone(set);

  const sparse = new Array(4);
  sparse[1] = 'x';
  sparse.extra = 'y';
  const csparse = structuredClone(sparse);

  class Widget {
    constructor() {
      this.x = 7;
    }
    method() {}
  }
  const widget = new Widget();
  Object.defineProperty(widget, 'hidden', { value: 99, enumerable: false });
  let getterCalls = 0;
  Object.defineProperty(widget, 'comp', {
    enumerable: true,
    get() {
      getterCalls++;
      return 123;
    },
  });
  const cwidget = structuredClone(widget);

  const cyc = { name: 'root' };
  cyc.self = cyc;
  cyc.shared = { n: 1 };
  cyc.pair = [cyc.shared, cyc.shared];
  const ccyc = structuredClone(cyc);

  out.containers = {
    mapOk: cmap instanceof Map && cmap !== map && cmap.get('a') === 1 && cmap.get(cmap) === 'self',
    setOk: cset instanceof Set && cset !== set && cset.has(10) && cset.has(cset),
    sparseLen: csparse.length,
    sparseHas0: 0 in csparse,
    sparse1: csparse[1],
    sparseExtra: csparse.extra,
    widgetPlain: Object.getPrototypeOf(cwidget) === Object.prototype,
    widgetX: cwidget.x,
    widgetComp: cwidget.comp,
    widgetHidden: 'hidden' in cwidget,
    getterCalls,
    cycSelf: ccyc.self === ccyc && ccyc !== cyc,
    cycShared: ccyc.pair[0] === ccyc.pair[1] && ccyc.pair[0] !== cyc.shared,
  };

  // 5. Errors and DOMException
  const errTypes = [Error, EvalError, RangeError, ReferenceError, SyntaxError, TypeError, URIError];
  out.errorsCloned = errTypes.map((E) => {
    const orig = new E('boom', { cause: { why: E.name } });
    const c = structuredClone(orig);
    return {
      sameClass: c instanceof E,
      name: c.name,
      message: c.message,
      cause: c.cause,
      hasStack: typeof c.stack === 'string' && c.stack.length > 0,
    };
  });

  const eCycle = new TypeError('cycle');
  eCycle.cause = eCycle;
  const ceCycle = structuredClone(eCycle);
  out.errorCauseCycle = ceCycle instanceof TypeError && ceCycle.cause === ceCycle;

  const de = new DOMException('aborted', 'AbortError');
  const cde = structuredClone(de);
  out.domExceptionCloned = {
    isDom: cde instanceof DOMException,
    name: cde.name,
    message: cde.message,
    code: cde.code,
  };

  // 6. DataCloneError and validation errors
  const abDetached = new ArrayBuffer(4);
  structuredClone(abDetached, { transfer: [abDetached] });
  const abGood = new ArrayBuffer(4);
  let failedTransferNotDetached = false;
  try {
    structuredClone([abGood, () => {}], { transfer: [abGood] });
  } catch {
    failedTransferNotDetached = abGood.byteLength === 4;
  }
  out.failedTransferNotDetached = failedTransferNotDetached;

  out.cloneErrors = {
    noArgs: cap(() => structuredClone()),
    badOpts: cap(() => structuredClone(1, 123)),
    badTransfer: cap(() => structuredClone(1, { transfer: 123 })),
    fn: cap(() => structuredClone(() => {})),
    sym: cap(() => structuredClone(Symbol('s'))),
    weakMap: cap(() => structuredClone(new WeakMap())),
    weakSet: cap(() => structuredClone(new WeakSet())),
    weakRef: cap(() => structuredClone(new WeakRef({}))),
    promise: cap(() => structuredClone(Promise.resolve(1))),
    url: cap(() => structuredClone(new URL('https://example.com'))),
    usp: cap(() => structuredClone(new URLSearchParams('a=1'))),
    detachedInput: cap(() => structuredClone(abDetached)),
    detachedTransfer: cap(() => structuredClone(1, { transfer: [abDetached] })),
    dupTransfer: cap(() => {
      const a = new ArrayBuffer(4);
      return structuredClone(a, { transfer: [a, a] });
    }),
    badTransferItem: cap(() => structuredClone(1, { transfer: [{}] })),
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runStructuredCloneCases(), null, 2) + '\n');
}
