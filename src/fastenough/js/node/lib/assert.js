// require('assert') and assert.strict.
'use strict';

const { AssertionError } = require('internal/assert/assertion_error');
const { isDeepEqual, isDeepStrictEqual } = require('internal/assert/comparisons');
const { codes } = require('internal/errors');
const { inspect } = require('internal/util/inspect');
const { isRegExp } = require('internal/util/types');

const {
  keys: ObjectKeys,
  is: ObjectIs,
  prototype: ObjectPrototype,
} = Object;
const { apply: ReflectApply } = Reflect;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const isPrototypeOf = uncurry(ObjectPrototype.isPrototypeOf);
const regExpExec = uncurry(RegExp.prototype.exec);
const regExpTest = (re, s) => regExpExec(re, s) !== null;
const strSplit = uncurry(String.prototype.split);
const strTrim = uncurry(String.prototype.trim);

let fsMod;

function readOkExpression(stackStartFn, value) {
  const holder = {};
  if (typeof Error.captureStackTrace === 'function') {
    Error.captureStackTrace(holder, stackStartFn);
  }
  const stack = holder.stack;
  if (typeof stack === 'string') {
    const lines = strSplit(stack, '\n');
    for (let i = 1; i < lines.length; i++) {
      const m = regExpExec(/at (?:.*\()?(.+?):(\d+):(\d+)\)?$/, lines[i]);
      if (!m) continue;
      const file = m[1];
      const lineNo = Number(m[2]);
      if (file.startsWith('node:') || file.startsWith('[')) break;
      try {
        if (fsMod === undefined) fsMod = require('fs');
        const source = fsMod.readFileSync(file, 'utf8');
        const srcLines = strSplit(source, /\r\n|[\n\r\u2028\u2029]/);
        const raw = srcLines[lineNo - 1];
        if (typeof raw === 'string') {
          const trimmed = strTrim(raw);
          if (trimmed.length > 0) return trimmed.replace(/;$/, '');
        }
      } catch {
        // Fall through to inspect fallback.
      }
      break;
    }
  }
  const name = stackStartFn === ok ? 'assert.ok' : 'assert';
  return `${name}(${inspect(value)})`;
}

function innerFail(obj) {
  if (obj.message instanceof Error) throw obj.message;
  throw new AssertionError(obj);
}

function innerOk(fn, argLen, value, message) {
  if (!value) {
    let generated = false;
    let msg = message;
    if (argLen === 0) {
      msg = 'No value argument passed to `assert.ok()`';
      generated = true;
    } else if (msg === undefined) {
      msg =
        'The expression evaluated to a falsy value:\n\n' +
        `  ${readOkExpression(fn, value)}\n`;
      generated = true;
    } else if (msg instanceof Error) {
      throw msg;
    }
    const err = new AssertionError({
      actual: value,
      expected: true,
      operator: '==',
      message: msg,
      stackStartFn: fn,
    });
    err.generatedMessage = generated;
    throw err;
  }
}

function assert(value, message) {
  innerOk(assert, arguments.length, value, message);
}

function ok(value, message) {
  innerOk(ok, arguments.length, value, message);
}

function fail(actual, expected, message, operator, stackStartFn) {
  const argsLen = arguments.length;
  let internalMessage;
  if (argsLen === 0) {
    internalMessage = undefined;
  } else if (argsLen === 1) {
    if (actual instanceof Error) throw actual;
    internalMessage = String(actual);
  } else {
    if (actual instanceof Error) throw actual;
    internalMessage = String(actual);
  }
  const err = new AssertionError({
    message: internalMessage,
    actual: undefined,
    expected: undefined,
    operator: operator || 'fail',
    stackStartFn: stackStartFn || fail,
  });
  throw err;
}

function equal(actual, expected, message) {
  if (arguments.length < 2) {
    throw new codes.ERR_INVALID_ARG_TYPE('expected', 'any', undefined);
  }
  // eslint-disable-next-line eqeqeq
  if (actual != expected && (!Number.isNaN(actual) || !Number.isNaN(expected))) {
    innerFail({
      actual,
      expected,
      message,
      operator: '==',
      stackStartFn: equal,
    });
  }
}

function notEqual(actual, expected, message) {
  if (arguments.length < 2) {
    throw new codes.ERR_INVALID_ARG_TYPE('expected', 'any', undefined);
  }
  // eslint-disable-next-line eqeqeq
  if (actual == expected || (Number.isNaN(actual) && Number.isNaN(expected))) {
    innerFail({
      actual,
      expected,
      message,
      operator: '!=',
      stackStartFn: notEqual,
    });
  }
}

function strictEqual(actual, expected, message) {
  if (!ObjectIs(actual, expected)) {
    innerFail({
      actual,
      expected,
      message,
      operator: 'strictEqual',
      stackStartFn: strictEqual,
    });
  }
}

function notStrictEqual(actual, expected, message) {
  if (ObjectIs(actual, expected)) {
    innerFail({
      actual,
      expected,
      message,
      operator: 'notStrictEqual',
      stackStartFn: notStrictEqual,
    });
  }
}

function deepEqual(actual, expected, message) {
  if (!isDeepEqual(actual, expected)) {
    innerFail({
      actual,
      expected,
      message,
      operator: 'deepEqual',
      stackStartFn: deepEqual,
    });
  }
}

function notDeepEqual(actual, expected, message) {
  if (isDeepEqual(actual, expected)) {
    innerFail({
      actual,
      expected,
      message,
      operator: 'notDeepEqual',
      stackStartFn: notDeepEqual,
    });
  }
}

function deepStrictEqual(actual, expected, message) {
  if (!isDeepStrictEqual(actual, expected)) {
    innerFail({
      actual,
      expected,
      message,
      operator: 'deepStrictEqual',
      stackStartFn: deepStrictEqual,
    });
  }
}

function notDeepStrictEqual(actual, expected, message) {
  if (isDeepStrictEqual(actual, expected)) {
    innerFail({
      actual,
      expected,
      message,
      operator: 'notDeepStrictEqual',
      stackStartFn: notDeepStrictEqual,
    });
  }
}

// Comparison class used by `throws` when matching against a plain object.
class Comparison {
  constructor(obj, keys, actual) {
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      if (actual !== undefined) {
        if (actual !== null && typeof actual === 'object' && key in actual) {
          this[key] = actual[key];
        }
      } else {
        this[key] = obj[key];
      }
    }
  }
}

function checkExpectedType(expected, fnName) {
  if (expected === undefined) return;
  if (typeof expected === 'function') return;
  if (isRegExp(expected)) return;
  if (typeof expected === 'object' && expected !== null) {
    if (fnName === 'throws' || fnName === 'rejects') {
      if (ObjectKeys(expected).length === 0) {
        throw new codes.ERR_INVALID_ARG_VALUE(
          'error',
          expected,
          'may not be an empty object'
        );
      }
    }
    return;
  }
  throw new codes.ERR_INVALID_ARG_TYPE(
    'error',
    ['Function', 'Error', 'RegExp', 'Object'],
    expected
  );
}

function expectsError(stackStartFn, actual, error, message) {
  if (typeof error === 'string') {
    if (arguments.length === 4 && message !== undefined) {
      throw new codes.ERR_AMBIGUOUS_ARGUMENT(
        'error',
        `The error message "${error}" is identical to the message.`
      );
    }
    message = error;
    error = undefined;
  }

  let isError = false;
  if (actual !== NO_EXCEPTION_SENTINEL) {
    isError = true;
  }

  if (!isError) {
    let details = '';
    if (error && error.name) {
      details += ` (${error.name})`;
    }
    details += message ? `: ${message}` : '.';
    const fnType =
      stackStartFn === rejects ? 'rejection' : 'exception';
    innerFail({
      actual: undefined,
      expected: error,
      operator: stackStartFn.name,
      message: `Missing expected ${fnType}${details}`,
      stackStartFn,
    });
  }

  if (!error) return;

  if (typeof error === 'function') {
    if (error.prototype !== undefined && actual instanceof error) {
      return;
    }
    if (isPrototypeOf(Error, error)) {
      if (message) {
        innerFail({
          actual,
          expected: error,
          operator: stackStartFn.name,
          message,
          stackStartFn,
        });
      }
      const receivedName =
        actual !== null && typeof actual === 'object' && actual.name
          ? actual.name
          : typeof actual;
      const errMsg =
        actual !== null && typeof actual === 'object' && typeof actual.message === 'string'
          ? `\n\nError message:\n\n${actual.message}`
          : '';
      const err = new AssertionError({
        actual,
        expected: error,
        operator: stackStartFn.name,
        message:
          `The error is expected to be an instance of "${error.name}". ` +
          `Received "${receivedName}"${errMsg}`,
        stackStartFn,
      });
      err.generatedMessage = true;
      throw err;
    }
    const validated = ReflectApply(error, undefined, [actual]);
    if (validated !== true) {
      if (message) {
        innerFail({
          actual,
          expected: error,
          operator: stackStartFn.name,
          message,
          stackStartFn,
        });
      }
      const shown = actual instanceof Error ? String(actual) : inspect(actual);
      const err = new AssertionError({
        actual,
        expected: error,
        operator: stackStartFn.name,
        message:
          'The validation function is expected to return "true". ' +
          `Received ${inspect(validated)}\n\nCaught error:\n\n${shown}`,
        stackStartFn,
      });
      err.generatedMessage = true;
      throw err;
    }
    return;
  }

  if (isRegExp(error)) {
    const str = typeof actual === 'string' ? actual : String(actual);
    if (!regExpTest(error, str)) {
      if (message) {
        innerFail({
          actual,
          expected: error,
          operator: stackStartFn.name,
          message,
          stackStartFn,
        });
      }
      const err = new AssertionError({
        actual,
        expected: error,
        operator: stackStartFn.name,
        message:
          `The input did not match the regular expression ${error}. ` +
          `Input:\n\n${inspect(str)}\n`,
        stackStartFn,
      });
      err.generatedMessage = true;
      throw err;
    }
    return;
  }

  if (typeof error === 'object' && error !== null) {
    const keys = ObjectKeys(error);
    if (actual === null || typeof actual !== 'object') {
      throw new AssertionError({
        actual,
        expected: error,
        operator: stackStartFn.name,
        message: message || `Expected error to be an object, got ${inspect(actual)}`,
        stackStartFn,
      });
    }
    const actualCmp = new Comparison(error, keys, actual);
    const expectedCmp = new Comparison(error, keys, undefined);
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      const expVal = error[key];
      if (isRegExp(expVal)) {
        if (typeof actual[key] === 'string' && regExpTest(expVal, actual[key])) {
          expectedCmp[key] = actualCmp[key];
          continue;
        }
      }
      if (!isDeepStrictEqual(actualCmp[key], expectedCmp[key]) || !(key in actual)) {
        if (message) {
          innerFail({
            actual: actualCmp,
            expected: expectedCmp,
            operator: stackStartFn.name,
            message,
            stackStartFn,
          });
        }
        const err = new AssertionError({
          actual: actualCmp,
          expected: expectedCmp,
          operator: 'deepStrictEqual',
          stackStartFn,
        });
        err.operator = stackStartFn.name;
        throw err;
      }
    }
  }
}

function expectsNoError(stackStartFn, actual, error, message) {
  if (actual === NO_EXCEPTION_SENTINEL) return;
  if (typeof error === 'string') {
    message = error;
    error = undefined;
  }
  const fnType =
    stackStartFn === doesNotReject ? 'rejection' : 'exception';

  if (error) {
    let matches = false;
    if (typeof error === 'function') {
      if (error.prototype !== undefined && actual instanceof error) {
        matches = true;
      } else if (!isPrototypeOf(Error, error)) {
        matches = ReflectApply(error, undefined, [actual]) === true;
      }
    } else if (isRegExp(error)) {
      matches = regExpTest(error, typeof actual === 'string' ? actual : String(actual));
    }
    if (!matches) {
      throw actual;
    }
  }

  const header = message
    ? `Got unwanted ${fnType}: ${message}`
    : `Got unwanted ${fnType}.`;
  const actualMsg =
    actual !== null && typeof actual === 'object' && typeof actual.message === 'string'
      ? `\nActual message: "${actual.message}"`
      : '';
  const err = new AssertionError({
    actual,
    expected: undefined,
    operator: stackStartFn.name,
    message: `${header}${actualMsg}`,
    stackStartFn,
  });
  err.generatedMessage = false;
  throw err;
}

const NO_EXCEPTION_SENTINEL = Symbol('NO_EXCEPTION');

function throws(fn, error, message) {
  if (typeof fn !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('fn', 'function', fn);
  }
  if (typeof error === 'string') {
    if (message !== undefined) {
      throw new codes.ERR_AMBIGUOUS_ARGUMENT(
        'error',
        `The error message "${error}" is identical to the message.`
      );
    }
  } else {
    checkExpectedType(error, 'throws');
  }
  let actual = NO_EXCEPTION_SENTINEL;
  try {
    ReflectApply(fn, undefined, []);
  } catch (err) {
    actual = err;
  }
  expectsError(throws, actual, error, message);
}

function doesNotThrow(fn, error, message) {
  if (typeof fn !== 'function') {
    throw new codes.ERR_INVALID_ARG_TYPE('fn', 'function', fn);
  }
  let actual = NO_EXCEPTION_SENTINEL;
  try {
    ReflectApply(fn, undefined, []);
  } catch (err) {
    actual = err;
  }
  expectsNoError(doesNotThrow, actual, error, message);
}

function waitForPromise(promiseFn) {
  if (typeof promiseFn === 'function') {
    const res = ReflectApply(promiseFn, undefined, []);
    if (res === null || (typeof res !== 'object' && typeof res !== 'function') ||
        typeof res.then !== 'function') {
      throw new codes.ERR_INVALID_RETURN_VALUE(
        'instance of Promise',
        'promiseFn',
        res
      );
    }
    return res;
  }
  if (
    promiseFn === null ||
    (typeof promiseFn !== 'object' && typeof promiseFn !== 'function') ||
    typeof promiseFn.then !== 'function'
  ) {
    throw new codes.ERR_INVALID_ARG_TYPE(
      'promiseFn',
      ['function', 'Promise'],
      promiseFn
    );
  }
  return promiseFn;
}

async function rejects(promiseFn, error, message) {
  if (typeof error === 'string') {
    if (message !== undefined) {
      throw new codes.ERR_AMBIGUOUS_ARGUMENT(
        'error',
        `The error message "${error}" is identical to the message.`
      );
    }
  } else {
    checkExpectedType(error, 'rejects');
  }
  const promise = waitForPromise(promiseFn);
  let actual = NO_EXCEPTION_SENTINEL;
  try {
    await promise;
  } catch (err) {
    actual = err;
  }
  expectsError(rejects, actual, error, message);
}

async function doesNotReject(promiseFn, error, message) {
  const promise = waitForPromise(promiseFn);
  let actual = NO_EXCEPTION_SENTINEL;
  try {
    await promise;
  } catch (err) {
    actual = err;
  }
  expectsNoError(doesNotReject, actual, error, message);
}

function match(string, regexp, message) {
  if (!isRegExp(regexp)) {
    throw new codes.ERR_INVALID_ARG_TYPE('regexp', 'RegExp', regexp);
  }
  if (typeof string !== 'string') {
    if (message instanceof Error) throw message;
    const msg =
      message !== undefined
        ? String(message)
        : new codes.ERR_INVALID_ARG_TYPE('string', 'string', string).message;
    const err = new AssertionError({
      actual: string,
      expected: regexp,
      operator: 'match',
      message: msg,
      stackStartFn: match,
    });
    err.generatedMessage = message === undefined;
    throw err;
  }
  if (!regExpTest(regexp, string)) {
    if (message instanceof Error) throw message;
    const err = new AssertionError({
      actual: string,
      expected: regexp,
      operator: 'match',
      message:
        message !== undefined
          ? String(message)
          : `The input did not match the regular expression ${regexp}. ` +
            `Input:\n\n${inspect(string)}\n`,
      stackStartFn: match,
    });
    err.generatedMessage = message === undefined;
    throw err;
  }
}

function doesNotMatch(string, regexp, message) {
  if (!isRegExp(regexp)) {
    throw new codes.ERR_INVALID_ARG_TYPE('regexp', 'RegExp', regexp);
  }
  if (typeof string !== 'string') {
    if (message instanceof Error) throw message;
    const msg =
      message !== undefined
        ? String(message)
        : new codes.ERR_INVALID_ARG_TYPE('string', 'string', string).message;
    const err = new AssertionError({
      actual: string,
      expected: regexp,
      operator: 'doesNotMatch',
      message: msg,
      stackStartFn: doesNotMatch,
    });
    err.generatedMessage = message === undefined;
    throw err;
  }
  if (regExpTest(regexp, string)) {
    if (message instanceof Error) throw message;
    const err = new AssertionError({
      actual: string,
      expected: regexp,
      operator: 'doesNotMatch',
      message:
        message !== undefined
          ? String(message)
          : `The input was expected to not match the regular expression ${regexp}. ` +
            `Input:\n\n${inspect(string)}\n`,
      stackStartFn: doesNotMatch,
    });
    err.generatedMessage = message === undefined;
    throw err;
  }
}

function ifError(err) {
  if (err !== null && err !== undefined) {
    let message = 'ifError got unwanted exception: ';
    if (typeof err === 'object' && typeof err.message === 'string') {
      if (err.message.length === 0 && err.constructor) {
        message += err.constructor.name;
      } else {
        message += err.message;
      }
    } else {
      message += inspect(err);
    }
    const newErr = new AssertionError({
      actual: err,
      expected: null,
      operator: 'ifError',
      message,
      stackStartFn: ifError,
    });
    newErr.generatedMessage = false;
    throw newErr;
  }
}

function strict(value, message) {
  innerOk(strict, arguments.length, value, message);
}

assert.AssertionError = AssertionError;
assert.ok = ok;
assert.fail = fail;
assert.equal = equal;
assert.notEqual = notEqual;
assert.deepEqual = deepEqual;
assert.notDeepEqual = notDeepEqual;
assert.deepStrictEqual = deepStrictEqual;
assert.notDeepStrictEqual = notDeepStrictEqual;
assert.strictEqual = strictEqual;
assert.notStrictEqual = notStrictEqual;
assert.match = match;
assert.doesNotMatch = doesNotMatch;
assert.throws = throws;
assert.rejects = rejects;
assert.doesNotThrow = doesNotThrow;
assert.doesNotReject = doesNotReject;
assert.ifError = ifError;

strict.AssertionError = AssertionError;
strict.ok = ok;
strict.fail = fail;
strict.equal = strictEqual;
strict.notEqual = notStrictEqual;
strict.deepEqual = deepStrictEqual;
strict.notDeepEqual = notDeepStrictEqual;
strict.deepStrictEqual = deepStrictEqual;
strict.notDeepStrictEqual = notDeepStrictEqual;
strict.strictEqual = strictEqual;
strict.notStrictEqual = notStrictEqual;
strict.match = match;
strict.doesNotMatch = doesNotMatch;
strict.throws = throws;
strict.rejects = rejects;
strict.doesNotThrow = doesNotThrow;
strict.doesNotReject = doesNotReject;
strict.ifError = ifError;
strict.strict = strict;

assert.strict = strict;

module.exports = assert;
