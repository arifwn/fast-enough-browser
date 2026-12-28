// AssertionError and diff formatting (`internal/assert/assertion_error`).
'use strict';

const { codes } = require('internal/errors');
const { inspect } = require('internal/util/inspect');

const {
  defineProperty: ObjectDefineProperty,
} = Object;
const uncurry = Function.prototype.bind.bind(Function.prototype.call);
const strSplit = uncurry(String.prototype.split);
const strEndsWith = uncurry(String.prototype.endsWith);
const strSlice = uncurry(String.prototype.slice);
const arrayPush = uncurry(Array.prototype.push);
const arrayJoin = uncurry(Array.prototype.join);
const { min } = Math;

const readableOperator = {
  deepStrictEqual: 'Expected values to be strictly deep-equal:',
  strictEqual: 'Expected values to be strictly equal:',
  deepEqual: 'Expected values to be loosely deep-equal:',
  notDeepStrictEqual: 'Expected "actual" not to be strictly deep-equal to:',
  notStrictEqual: 'Expected "actual" to be strictly unequal to:',
  notDeepEqual: 'Expected values not to be loosely deep-equal:',
};

function inspectValue(val) {
  return inspect(val, {
    compact: false,
    customInspect: false,
    depth: 1000,
    maxArrayLength: Infinity,
    maxStringLength: Infinity,
    sorted: true,
    getters: false,
  });
}

function stripComma(line) {
  return strEndsWith(line, ',') ? strSlice(line, 0, -1) : line;
}

// Line-by-line LCS diff matching Node's `+ actual - expected` output.
function diffLines(actualLines, expectedLines) {
  const m = actualLines.length;
  const n = expectedLines.length;
  if (m * n > 250000) {
    const out = [];
    for (let i = 0; i < m; i++) arrayPush(out, `+ ${actualLines[i]}`);
    for (let j = 0; j < n; j++) arrayPush(out, `- ${expectedLines[j]}`);
    return out;
  }

  const dp = new Array((m + 1) * (n + 1)).fill(0);
  const stride = n + 1;
  for (let i = m - 1; i >= 0; i--) {
    const ai = stripComma(actualLines[i]);
    for (let j = n - 1; j >= 0; j--) {
      if (ai === stripComma(expectedLines[j])) {
        dp[i * stride + j] = dp[(i + 1) * stride + j + 1] + 1;
      } else {
        const down = dp[(i + 1) * stride + j];
        const right = dp[i * stride + j + 1];
        dp[i * stride + j] = down >= right ? down : right;
      }
    }
  }

  const out = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (stripComma(actualLines[i]) === stripComma(expectedLines[j])) {
      const line = strEndsWith(actualLines[i], ',')
        ? actualLines[i]
        : expectedLines[j];
      arrayPush(out, `  ${line}`);
      i++;
      j++;
    } else if (dp[(i + 1) * stride + j] >= dp[i * stride + j + 1]) {
      arrayPush(out, `+ ${actualLines[i]}`);
      i++;
    } else {
      arrayPush(out, `- ${expectedLines[j]}`);
      j++;
    }
  }
  while (i < m) {
    arrayPush(out, `+ ${actualLines[i]}`);
    i++;
  }
  while (j < n) {
    arrayPush(out, `- ${expectedLines[j]}`);
    j++;
  }
  return out;
}

function createErrDiff(actual, expected, operator, customMessage) {
  const actualInspected = inspectValue(actual);
  const expectedInspected = inspectValue(expected);
  const header =
    customMessage !== undefined
      ? customMessage
      : readableOperator[operator] || '';

  if (operator === 'deepEqual' || operator === 'notDeepEqual') {
    const verb =
      operator === 'deepEqual'
        ? 'should loosely deep-equal'
        : 'should not loosely deep-equal';
    return `${header}\n\n${actualInspected}\n\n${verb}\n\n${expectedInspected}`;
  }

  if (operator === 'notStrictEqual') {
    if (actualInspected.length < 65 && !actualInspected.includes('\n')) {
      return `${header} ${actualInspected}`;
    }
    return `${header}\n\n${actualInspected}`;
  }

  if (operator === 'notDeepStrictEqual') {
    return `${header}\n\n${actualInspected}\n`;
  }

  const actualLines = strSplit(actualInspected, '\n');
  const expectedLines = strSplit(expectedInspected, '\n');

  if (
    operator === 'strictEqual' &&
    actualLines.length === 1 &&
    expectedLines.length === 1
  ) {
    // eslint-disable-next-line eqeqeq
    const zeroDiff = actual == expected && (actual === 0 || expected === 0);
    if (!zeroDiff && actualInspected === expectedInspected) {
      const msg =
        customMessage !== undefined
          ? customMessage
          : 'Values have same structure but are not reference-equal:';
      return `${msg}\n\n${actualInspected}\n`;
    }
    if (
      !zeroDiff &&
      actualInspected.length + expectedInspected.length < 20 &&
      typeof actual !== 'string' ||
      (!zeroDiff &&
        typeof actual === 'string' &&
        !actual.includes('\n') &&
        actualInspected.length + expectedInspected.length < 20)
    ) {
      return `${header}\n\n${actualInspected} !== ${expectedInspected}\n`;
    }
  }

  if (
    actualLines.length === 1 &&
    expectedLines.length === 1 &&
    typeof actual === 'string' &&
    typeof expected === 'string'
  ) {
    const a = actualLines[0];
    const e = expectedLines[0];
    const limit = min(a.length, e.length);
    let pos = 0;
    while (pos < limit && a[pos] === e[pos]) pos++;
    let marker = '';
    if (pos < limit && (a.includes('\\n') || e.includes('\\n'))) {
      marker = `\n  ${' '.repeat(pos)}^`;
    }
    return `${header}\n+ actual - expected\n\n+ ${a}\n- ${e}${marker}\n`;
  }

  if (actualInspected === expectedInspected) {
    const msg =
      customMessage !== undefined
        ? customMessage
        : 'Values have same structure but are not reference-equal:';
    return `${msg}\n\n${actualInspected}\n`;
  }

  const lines = diffLines(actualLines, expectedLines);
  return `${header}\n+ actual - expected\n\n${arrayJoin(lines, '\n')}\n`;
}

class AssertionError extends Error {
  constructor(options) {
    if (typeof options !== 'object' || options === null) {
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
    const {
      message,
      actual,
      expected,
      operator,
      stackStartFn,
      diff = 'simple',
    } = options;

    let errMessage;
    let generated = false;
    if (message != null) {
      if (operator === 'strictEqual' || operator === 'deepStrictEqual') {
        errMessage = createErrDiff(actual, expected, operator, String(message));
      } else {
        errMessage = String(message);
      }
    } else {
      generated = true;
      if (operator in readableOperator) {
        errMessage = createErrDiff(actual, expected, operator, undefined);
      } else if (operator === 'fail') {
        errMessage = 'Failed';
      } else {
        errMessage = `${inspect(actual)} ${operator} ${inspect(expected)}`;
      }
    }

    super(errMessage);
    this.generatedMessage = generated;
    ObjectDefineProperty(this, 'name', {
      value: 'AssertionError',
      writable: true,
      enumerable: false,
      configurable: true,
    });
    this.code = 'ERR_ASSERTION';
    this.actual = actual;
    this.expected = expected;
    this.operator = operator;
    this.diff = diff;

    if (typeof Error.captureStackTrace === 'function') {
      Error.captureStackTrace(this, stackStartFn || AssertionError);
    }
  }

  toString() {
    return `${this.name} [${this.code}]: ${this.message}`;
  }
}

module.exports = { AssertionError };
