// Differential test cases for DOMException, Event, CustomEvent, and EventTarget.
// Run with `node tests/js/node/web2/data/events_web.js > tests/js/node/web2/data/events_web.json`.
'use strict';

function cap(fn) {
  try {
    return { ok: fn() };
  } catch (e) {
    return { err: true, name: e.name, code: e.code || null, message: e.message };
  }
}

function runEventsWebCases() {
  const out = {};

  // 1. DOMException
  const constNames = [
    'INDEX_SIZE_ERR', 'DOMSTRING_SIZE_ERR', 'HIERARCHY_REQUEST_ERR', 'WRONG_DOCUMENT_ERR',
    'INVALID_CHARACTER_ERR', 'NO_DATA_ALLOWED_ERR', 'NO_MODIFICATION_ALLOWED_ERR', 'NOT_FOUND_ERR',
    'NOT_SUPPORTED_ERR', 'INUSE_ATTRIBUTE_ERR', 'INVALID_STATE_ERR', 'SYNTAX_ERR',
    'INVALID_MODIFICATION_ERR', 'NAMESPACE_ERR', 'INVALID_ACCESS_ERR', 'VALIDATION_ERR',
    'TYPE_MISMATCH_ERR', 'SECURITY_ERR', 'NETWORK_ERR', 'ABORT_ERR',
    'URL_MISMATCH_ERR', 'QUOTA_EXCEEDED_ERR', 'TIMEOUT_ERR', 'INVALID_NODE_TYPE_ERR',
    'DATA_CLONE_ERR',
  ];
  out.domExceptionConstants = constNames.map((k) => [k, DOMException[k], DOMException.prototype[k]]);

  const errorNames = [
    undefined, 'IndexSizeError', 'DOMStringSizeError', 'HierarchyRequestError',
    'WrongDocumentError', 'InvalidCharacterError', 'NoDataAllowedError',
    'NoModificationAllowedError', 'NotFoundError', 'NotSupportedError',
    'InUseAttributeError', 'InvalidStateError', 'SyntaxError',
    'InvalidModificationError', 'NamespaceError', 'InvalidAccessError',
    'ValidationError', 'TypeMismatchError', 'SecurityError', 'NetworkError',
    'AbortError', 'URLMismatchError', 'QuotaExceededError', 'TimeoutError',
    'InvalidNodeTypeError', 'DataCloneError', 'CustomName',
  ];
  out.domExceptionInstances = errorNames.map((n) => {
    const d = n === undefined ? new DOMException() : new DOMException('msg', n);
    return {
      name: d.name,
      message: d.message,
      code: d.code,
      isError: d instanceof Error,
      tag: Object.prototype.toString.call(d),
    };
  });

  // 2. Event & CustomEvent
  const ev = new Event('click', { bubbles: true, cancelable: true, composed: true });
  ev.returnValue = false;
  ev.returnValue = true;
  ev.cancelBubble = true;
  const ce = new CustomEvent('custom', { detail: { a: 1 }, cancelable: true });
  const ceDefault = new CustomEvent('empty');
  out.eventMeta = {
    constants: [Event.NONE, Event.CAPTURING_PHASE, Event.AT_TARGET, Event.BUBBLING_PHASE],
    type: ev.type,
    bubbles: ev.bubbles,
    cancelable: ev.cancelable,
    composed: ev.composed,
    defaultPrevented: ev.defaultPrevented,
    returnValue: ev.returnValue,
    cancelBubble: ev.cancelBubble,
    isTrusted: ev.isTrusted,
    target: ev.target,
    currentTarget: ev.currentTarget,
    srcElement: ev.srcElement,
    eventPhase: ev.eventPhase,
    composedPathBefore: ev.composedPath(),
    timeStampType: typeof ev.timeStamp,
    customDetail: ce.detail,
    customDefaultDetail: ceDefault.detail,
  };

  // 3. EventTarget dispatch order, `this`, once, passive, capture, remove, stopImmediatePropagation
  const et = new EventTarget();
  const log = [];
  const fnSame = function (e) {
    log.push(['fnSame', this === et, e.target === et]);
  };
  const fnCheckCurrent = function (e) {
    log.push(['first', e.currentTarget === et, e.eventPhase, e.composedPath()[0] === et]);
  };
  const objListener = {
    tag: 'obj',
    handleEvent(e) {
      log.push(['obj', this === objListener, this.tag, e.type]);
    },
  };
  const toRemove = () => log.push(['shouldNotRun']);
  const onceFn = () => log.push(['once']);

  et.addEventListener('test', fnCheckCurrent, { once: true });
  et.addEventListener('test', fnSame);
  et.addEventListener('test', fnSame); // duplicate ignored
  et.addEventListener('test', fnSame, true); // different capture allowed
  et.addEventListener('test', objListener);
  et.addEventListener('test', onceFn, { once: true });
  let added = false;
  et.addEventListener('test', () => {
    log.push(['remover']);
    et.removeEventListener('test', toRemove);
    if (!added) {
      added = true;
      et.addEventListener('test', () => log.push(['addedDuringDispatch']));
    }
  });
  et.addEventListener('test', toRemove);

  const e1 = new Event('test', { cancelable: true });
  const r1 = et.dispatchEvent(e1);
  const r2 = et.dispatchEvent(new Event('test'));
  out.dispatchOrder = { log, r1, r2, afterTarget: e1.target === et, afterCurrent: e1.currentTarget, afterPhase: e1.eventPhase };

  // 4. Passive & stopImmediatePropagation
  const et2 = new EventTarget();
  const log2 = [];
  et2.addEventListener('p', (e) => {
    e.preventDefault();
    log2.push(['passive', e.defaultPrevented]);
  }, { passive: true });
  et2.addEventListener('p', (e) => {
    e.preventDefault();
    log2.push(['active', e.defaultPrevented]);
    e.stopImmediatePropagation();
  });
  et2.addEventListener('p', () => log2.push(['afterStop']));
  const retP = et2.dispatchEvent(new Event('p', { cancelable: true }));
  out.passiveAndStop = { log2, retP };

  // 5. Errors
  out.errors = {
    eventMissing: cap(() => new Event()),
    customEventMissing: cap(() => new CustomEvent()),
    addMissing: cap(() => et.addEventListener()),
    addBadListener: cap(() => et.addEventListener('a', 123)),
    dispatchMissing: cap(() => et.dispatchEvent()),
    dispatchBad: cap(() => et.dispatchEvent({})),
    reentrant: (() => {
      const re = new Event('re');
      const t = new EventTarget();
      let res = null;
      t.addEventListener('re', () => { res = cap(() => t.dispatchEvent(re)); });
      t.dispatchEvent(re);
      return res;
    })(),
  };

  return out;
}

if (typeof module !== 'undefined' && require.main === module) {
  process.stdout.write(JSON.stringify(runEventsWebCases(), null, 2) + '\n');
}
