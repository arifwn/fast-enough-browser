// Differential test cases for AbortController and AbortSignal.
// Run with `node tests/js/node/web2/data/abort.js > tests/js/node/web2/data/abort.json`.
'use strict';

function cap(fn) {
  try {
    return { ok: fn() };
  } catch (e) {
    return { err: true, name: e.name, code: e.code || null, message: e.message };
  }
}

function runAbortCases() {
  const out = {};

  const ac = new AbortController();
  const sig = ac.signal;
  const order = [];
  let trusted = null;

  sig.addEventListener('abort', (e) => {
    trusted = e.isTrusted;
    order.push('L1');
  });
  sig.onabort = () => order.push('onabort');
  sig.addEventListener('abort', () => order.push('L2'));

  const before = {
    isEventTarget: sig instanceof EventTarget,
    sameSignal: ac.signal === sig,
    aborted: sig.aborted,
    reasonIsUndefined: sig.reason === undefined,
    onabort: sig.onabort !== null,
  };

  ac.abort();
  ac.abort('second'); // ignored

  out.controllerBasic = {
    before,
    order,
    trusted,
    aborted: sig.aborted,
    reasonIsDomEx: sig.reason instanceof DOMException,
    reasonName: sig.reason.name,
    reasonCode: sig.reason.code,
    reasonMessage: sig.reason.message,
  };

  // Custom reason including null / undefined / string
  const ac2 = new AbortController();
  ac2.abort(null);
  const sAbortUndef = AbortSignal.abort();
  const sAbortCustom = AbortSignal.abort('stop');
  out.reasons = {
    abortNull: ac2.signal.reason,
    staticUndefName: sAbortUndef.reason.name,
    staticUndefCode: sAbortUndef.reason.code,
    staticCustom: sAbortCustom.reason,
  };

  // throwIfAborted
  let thrown = null;
  try { sAbortCustom.throwIfAborted(); } catch (e) { thrown = e; }
  new AbortController().signal.throwIfAborted();
  out.throwIfAborted = thrown;

  // AbortSignal.any
  const c1 = new AbortController();
  const c2 = new AbortController();
  const any1 = AbortSignal.any([c1.signal, c2.signal]);
  const anyOrder = [];
  any1.addEventListener('abort', () => anyOrder.push(['any1', any1.reason]));
  c2.abort('c2-reason');
  c1.abort('c1-reason');

  const already = AbortSignal.any([c1.signal, c2.signal]);
  const emptyAny = AbortSignal.any([]);
  out.anyCases = {
    any1Aborted: any1.aborted,
    any1Reason: any1.reason,
    anyOrder,
    alreadyAborted: already.aborted,
    alreadyReason: already.reason,
    emptyAborted: emptyAny.aborted,
  };

  // addEventListener with signal option
  const et = new EventTarget();
  const sigCtrl = new AbortController();
  const etLog = [];
  et.addEventListener('ping', () => etLog.push('shouldNotFire'), { signal: AbortSignal.abort() });
  et.addEventListener('ping', () => etLog.push('removable'), { signal: sigCtrl.signal });
  et.dispatchEvent(new Event('ping'));
  sigCtrl.abort();
  et.dispatchEvent(new Event('ping'));
  out.listenerWithSignal = etLog;

  // Errors
  out.errors = {
    newSignal: cap(() => new AbortSignal()),
    timeoutNeg: cap(() => AbortSignal.timeout(-1)),
    timeoutNaN: cap(() => AbortSignal.timeout(NaN)),
    timeoutStr: cap(() => AbortSignal.timeout('10')),
    timeoutFloat: cap(() => AbortSignal.timeout(1.5)),
    anyNonIter: cap(() => AbortSignal.any(123)),
    anyBadElem: cap(() => AbortSignal.any([{}])),
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runAbortCases(), null, 2) + '\n');
}
