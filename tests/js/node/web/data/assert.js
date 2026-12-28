// Differential test cases for Node's `assert` and `assert/strict` modules.
// Run with `node tests/js/node/web/data/assert.js > tests/js/node/web/data/assert.json`.
'use strict';

function runAssertCases(assert, strict) {
  function cap(fn) {
    try {
      fn();
      return { threw: false };
    } catch (e) {
      return {
        threw: true,
        name: e.name,
        code: e.code || null,
        operator: e.operator || null,
        generatedMessage: e.generatedMessage !== undefined ? e.generatedMessage : null,
        message: e.message,
      };
    }
  }

  async function capAsync(fn) {
    try {
      await fn();
      return { threw: false };
    } catch (e) {
      return {
        threw: true,
        name: e.name,
        code: e.code || null,
        operator: e.operator || null,
        generatedMessage: e.generatedMessage !== undefined ? e.generatedMessage : null,
        message: e.message,
      };
    }
  }

  const sym = Symbol('k');
  const cycA1 = { x: 1 }; cycA1.self = cycA1;
  const cycA2 = { x: 1 }; cycA2.self = cycA2;
  const cycB = { x: 2 }; cycB.self = cycB;

  const syncCases = [
    ['ok_pass', () => assert.ok(1)],
    ['assert_pass', () => assert(true)],
    ['ok_fail_0', () => assert.ok(0)],
    ['assert_fail_false', () => assert(false)],
    ['ok_custom_msg', () => assert.ok(0, 'custom ok')],
    ['ok_custom_err', () => assert.ok(0, new TypeError('custom err'))],
    ['equal_pass', () => assert.equal(1, '1')],
    ['equal_nan', () => assert.equal(NaN, NaN)],
    ['equal_fail', () => assert.equal(1, 2)],
    ['notEqual_pass', () => assert.notEqual(1, 2)],
    ['notEqual_fail', () => assert.notEqual(1, '1')],
    ['strictEqual_pass', () => assert.strictEqual(1, 1)],
    ['strictEqual_nan', () => assert.strictEqual(NaN, NaN)],
    ['strictEqual_fail_num', () => assert.strictEqual(1, 2)],
    ['strictEqual_fail_type', () => assert.strictEqual(1, '1')],
    ['strictEqual_fail_zero', () => assert.strictEqual(+0, -0)],
    ['strictEqual_fail_obj', () => assert.strictEqual({ a: 1 }, { a: 1 })],
    ['strictEqual_custom_msg', () => assert.strictEqual(1, 2, 'must match')],
    ['strictEqual_str_diff', () => assert.strictEqual('a\nb\nc', 'a\nx\nc')],
    ['notStrictEqual_pass', () => assert.notStrictEqual(+0, -0)],
    ['notStrictEqual_fail', () => assert.notStrictEqual(1, 1)],

    // deepEqual (loose) vs deepStrictEqual (strict)
    ['deepEqual_loose_vals', () => assert.deepEqual({ a: 1, b: true }, { a: '1', b: 1 })],
    ['deepEqual_null_proto', () => assert.deepEqual(Object.assign(Object.create(null), { a: 1 }), { a: 1 })],
    ['deepEqual_sym_ignored', () => assert.deepEqual({ a: 1, [sym]: 1 }, { a: 1, [sym]: 2 })],
    ['deepEqual_buf_u8', () => assert.deepEqual(Buffer.from([1, 2]), new Uint8Array([1, 2]))],
    ['deepEqual_map_set_order', () => {
      assert.deepEqual(new Map([[1, 'a'], [2, 'b']]), new Map([['2', 'b'], ['1', 'a']]));
      assert.deepEqual(new Set([1, 2]), new Set([2, '1']));
    }],
    ['deepEqual_fail', () => assert.deepEqual({ a: 1, b: 2 }, { a: 1, b: 3 })],
    ['notDeepEqual_pass', () => assert.notDeepEqual({ a: 1 }, { a: 2 })],
    ['notDeepEqual_fail', () => assert.notDeepEqual({ a: 1 }, { a: '1' })],

    ['deepStrictEqual_pass', () => assert.deepStrictEqual(
      { a: 1, d: new Date(5), r: /ab/i, m: new Map([[1, 2]]), s: new Set([3, 4]), [sym]: 9 },
      { a: 1, d: new Date(5), r: /ab/i, m: new Map([[1, 2]]), s: new Set([4, 3]), [sym]: 9 }
    )],
    ['deepStrictEqual_nan_boxed', () => assert.deepStrictEqual(new Number(NaN), new Number(NaN))],
    ['deepStrictEqual_cycle_pass', () => assert.deepStrictEqual(cycA1, cycA2)],
    ['deepStrictEqual_cycle_fail', () => assert.deepStrictEqual(cycA1, cycB)],
    ['deepStrictEqual_proto_fail', () => assert.deepStrictEqual(Object.assign(Object.create(null), { a: 1 }), { a: 1 })],
    ['deepStrictEqual_zero_fail', () => assert.deepStrictEqual({ z: +0 }, { z: -0 })],
    ['deepStrictEqual_sym_fail', () => assert.deepStrictEqual({ [sym]: 1 }, { [sym]: 2 })],
    ['deepStrictEqual_ta_fail', () => assert.deepStrictEqual(new Uint8Array([1, 2]), new Int8Array([1, 2]))],
    ['deepStrictEqual_buf_u8_fail', () => assert.deepStrictEqual(Buffer.from([1, 2]), new Uint8Array([1, 2]))],
    ['deepStrictEqual_date_fail', () => assert.deepStrictEqual(new Date(1), new Date(2))],
    ['deepStrictEqual_regexp_fail', () => assert.deepStrictEqual(/a/g, /a/i)],
    ['deepStrictEqual_err_pass', () => assert.deepStrictEqual(new TypeError('x'), new TypeError('x'))],
    ['deepStrictEqual_err_name_fail', () => assert.deepStrictEqual(
      new TypeError('x'),
      Object.assign(new Error('x'), { name: 'TypeError' })
    )],
    ['deepStrictEqual_err_msg_fail', () => assert.deepStrictEqual(new Error('x'), new Error('y'))],
    ['deepStrictEqual_obj_diff', () => assert.deepStrictEqual({ a: 1, b: '2' }, { a: 1, b: 2 })],
    ['deepStrictEqual_arr_diff', () => assert.deepStrictEqual([1, 2, 3], [1, 4, 3])],
    ['deepStrictEqual_extra_key', () => assert.deepStrictEqual({ a: 1, b: 2 }, { a: 1 })],
    ['deepStrictEqual_missing_key', () => assert.deepStrictEqual({ a: 1 }, { a: 1, b: 2 })],
    ['deepStrictEqual_custom_msg', () => assert.deepStrictEqual({ a: 1 }, { a: 2 }, 'custom')],
    ['notDeepStrictEqual_pass', () => assert.notDeepStrictEqual({ a: 1 }, { a: '1' })],
    ['notDeepStrictEqual_fail', () => assert.notDeepStrictEqual({ a: 1 }, { a: 1 })],

    // throws / doesNotThrow
    ['throws_pass_any', () => assert.throws(() => { throw new Error('boom'); })],
    ['throws_pass_class', () => assert.throws(() => { throw new TypeError('x'); }, TypeError)],
    ['throws_pass_regexp', () => assert.throws(() => { throw new Error('bad 42'); }, /42/)],
    ['throws_pass_validator', () => assert.throws(() => { throw new Error('ok'); }, (e) => e.message === 'ok')],
    ['throws_pass_obj', () => assert.throws(() => { throw Object.assign(new TypeError('bad foo'), { code: 'E1' }); }, { name: 'TypeError', message: /foo/, code: 'E1' })],
    ['throws_fail_missing', () => assert.throws(() => {})],
    ['throws_fail_missing_msg', () => assert.throws(() => {}, 'expected boom')],
    ['throws_fail_missing_class', () => assert.throws(() => {}, TypeError)],
    ['throws_fail_class', () => assert.throws(() => { throw new TypeError('x'); }, RangeError)],
    ['throws_fail_regexp', () => assert.throws(() => { throw new Error('abc'); }, /xyz/)],
    ['throws_fail_validator', () => assert.throws(() => { throw new Error('no'); }, () => false)],
    ['throws_fail_obj', () => assert.throws(() => { throw Object.assign(new Error('a'), { code: 'E1' }); }, { code: 'E2' })],
    ['throws_fail_empty_obj', () => assert.throws(() => { throw new Error('a'); }, {})],
    ['doesNotThrow_pass', () => assert.doesNotThrow(() => 42)],
    ['doesNotThrow_fail', () => assert.doesNotThrow(() => { throw new Error('x'); })],
    ['doesNotThrow_rethrow_other_class', () => assert.doesNotThrow(() => { throw new RangeError('x'); }, TypeError)],
    ['doesNotThrow_fail_matching_re', () => assert.doesNotThrow(() => { throw new Error('abc'); }, /b/)],

    // match / doesNotMatch / fail / ifError
    ['match_pass', () => assert.match('hello world', /world/)],
    ['match_fail', () => assert.match('hello', /world/)],
    ['match_bad_str', () => assert.match(123, /a/)],
    ['match_bad_re', () => assert.match('a', 'a')],
    ['doesNotMatch_pass', () => assert.doesNotMatch('hello', /xyz/)],
    ['doesNotMatch_fail', () => assert.doesNotMatch('hello', /ell/)],
    ['fail_0', () => assert.fail()],
    ['fail_1', () => assert.fail('boom')],
    ['ifError_null', () => assert.ifError(null)],
    ['ifError_undef', () => assert.ifError(undefined)],
    ['ifError_str', () => assert.ifError('bad')],
    ['ifError_err', () => assert.ifError(new Error('inner'))],
    ['ifError_obj', () => assert.ifError({ a: 1 })],

    // strict mode
    ['strict_ref', () => { assert.ok(assert.strict === strict); }],
    ['strict_equal_fail', () => strict.equal(1, '1')],
    ['strict_deepEqual_fail', () => strict.deepEqual({ a: 1 }, { a: '1' })],
  ];

  const asyncCases = [
    ['rejects_pass_promise', () => assert.rejects(Promise.reject(new TypeError('r')), TypeError)],
    ['rejects_pass_fn', () => assert.rejects(async () => { throw new RangeError('r'); }, RangeError)],
    ['rejects_fail_resolved', () => assert.rejects(Promise.resolve(1))],
    ['rejects_fail_bad_arg', () => assert.rejects(123)],
    ['rejects_fail_non_promise', () => assert.rejects(() => 42)],
    ['doesNotReject_pass', () => assert.doesNotReject(Promise.resolve(1))],
    ['doesNotReject_fail', () => assert.doesNotReject(Promise.reject(new Error('boom')))],
  ];

  const syncResults = syncCases.map(([name, fn]) => [name, cap(fn)]);
  return Promise.all(asyncCases.map(async ([name, fn]) => [name, await capAsync(fn)])).then(
    (asyncResults) => ({
      sync: Object.fromEntries(syncResults),
      async: Object.fromEntries(asyncResults),
    })
  );
}

if (typeof module !== 'undefined' && require.main === module) {
  runAssertCases(require('assert'), require('assert/strict')).then((res) => {
    process.stdout.write(JSON.stringify(res, null, 2) + '\n');
  });
}
