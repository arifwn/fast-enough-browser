// Generate expected event/callback logs from Node for Phase 2 pipeline/finished tests:
//   node tests/js/node/streams/data/pipeline.mjs
import { writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';

const cases = {
  pipelineBasic: `
    const { Readable, Transform, Writable, pipeline } = require('stream');
    const log = [];
    const r = Readable.from(['a', 'b', 'c']);
    const t = new Transform({
      objectMode: true,
      transform(c, e, cb) { log.push('t:' + c); cb(null, c.toUpperCase()); }
    });
    const w = new Writable({
      objectMode: true,
      write(c, e, cb) { log.push('w:' + c); cb(); }
    });
    r.on('close', () => log.push('r.close'));
    t.on('close', () => log.push('t.close'));
    w.on('close', () => log.push('w.close'));
    pipeline(r, t, w, (err) => {
      log.push('cb:' + (err ? err.message : null));
      console.log(JSON.stringify(log));
    });
  `,

  pipelineArrayForm: `
    const { Readable, PassThrough, Writable, pipeline } = require('stream');
    const out = [];
    pipeline(
      [
        Readable.from(['x', 'y']),
        new PassThrough({ objectMode: true }),
        new Writable({ objectMode: true, write(c, e, cb) { out.push(c); cb(); } })
      ],
      (err) => {
        console.log(JSON.stringify({ err: err ?? null, out }));
      }
    );
  `,

  pipelineErrorMiddle: `
    const { Readable, Transform, Writable, pipeline } = require('stream');
    const log = [];
    const s1 = new Readable({
      highWaterMark: 4,
      read() { this.push('x'); },
      destroy(err, cb) { log.push('s1.destroy:' + (err && err.code)); cb(err); }
    });
    const t = new Transform({
      transform(c, e, cb) { log.push('t.transform'); cb(new Error('mid-fail')); }
    });
    const s3 = new Writable({
      write(c, e, cb) { cb(); },
      destroy(err, cb) { log.push('s3.destroy:' + (err && err.code)); cb(err); }
    });
    s1.on('close', () => log.push('s1.close'));
    t.on('close', () => log.push('t.close'));
    s3.on('close', () => log.push('s3.close'));
    pipeline(s1, t, s3, (err) => {
      log.push('cb:' + err.message);
      console.log(JSON.stringify(log));
    });
  `,

  pipelinePrematureClose: `
    const { Readable, Writable, pipeline } = require('stream');
    const log = [];
    const r = new Readable({ read() {} });
    const w = new Writable({ write(c, e, cb) { cb(); } });
    r.on('close', () => log.push('r.close'));
    w.on('close', () => log.push('w.close'));
    pipeline(r, w, (err) => {
      log.push('cb:' + err.code);
      console.log(JSON.stringify(log));
    });
    w.destroy();
  `,

  pipelineAsyncGenerator: `
    const { Readable, Writable, pipeline } = require('stream');
    const out = [];
    pipeline(
      Readable.from([1, 2, 3]),
      async function* (source) {
        for await (const n of source) {
          await Promise.resolve();
          yield String(n * 10);
        }
      },
      new Writable({
        objectMode: true,
        write(c, e, cb) { out.push(c); cb(); }
      }),
      (err) => {
        console.log(JSON.stringify({ err: err ?? null, out }));
      }
    );
  `,

  pipelinePromisesAndConsumer: `
    const { Readable, Writable } = require('stream');
    const { pipeline } = require('stream/promises');
    (async () => {
      const out = [];
      await pipeline(
        Readable.from(['one', 'two']),
        async function* (source) {
          for await (const s of source) yield s.toUpperCase();
        },
        new Writable({ objectMode: true, write(c, e, cb) { out.push(c); cb(); } })
      );

      const total = await pipeline(
        Readable.from([10, 20, 30]),
        async function (source) {
          let sum = 0;
          for await (const x of source) sum += x;
          return sum;
        }
      );

      let errMsg = null;
      try {
        await pipeline(
          Readable.from([1, 2]),
          async function* (source) {
            for await (const x of source) {
              if (x === 2) throw new Error('gen-boom');
              yield x;
            }
          },
          new Writable({ objectMode: true, write(c, e, cb) { cb(); } })
        );
      } catch (e) {
        errMsg = e.message;
      }

      console.log(JSON.stringify({ out, total, errMsg }));
    })();
  `,

  finishedEventsAndOptions: `
    const { Readable, Writable, finished } = require('stream');
    const { finished: finishedP } = require('stream/promises');
    const log = [];

    const r1 = new Readable({ read() { this.push('a'); this.push(null); } });
    finished(r1, err => log.push('r1-fin:' + (err ?? null)));
    r1.on('end', () => log.push('r1-end'));
    r1.on('close', () => log.push('r1-close'));
    r1.resume();

    const r2 = new Readable({ emitClose: false, read() { this.push('b'); this.push(null); } });
    finished(r2, err => log.push('r2-fin:' + (err ?? null)));
    r2.on('end', () => log.push('r2-end'));
    r2.resume();

    const r3 = new Readable({ read() {} });
    finished(r3, err => log.push('r3-fin:' + err.code));
    r3.destroy();

    const r4 = new Readable({ read() {} });
    r4.on('error', e => log.push('r4-err:' + e.message));
    finished(r4, { error: false }, err => log.push('r4-fin:' + (err ? err.message : null)));
    r4.destroy(new Error('ignored-by-fin'));

    (async () => {
      const w = new Writable({ write(c, e, cb) { cb(); } });
      const p = finishedP(w);
      w.end('done');
      await p;
      log.push('w-fin-p');
      console.log(JSON.stringify(log));
    })();
  `,

  addAbortSignalMinimal: `
    const { Readable, addAbortSignal, finished } = require('stream');
    const { pipeline } = require('stream/promises');
    function makeSignal() {
      const listeners = new Set();
      return {
        aborted: false,
        reason: undefined,
        addEventListener(type, fn) { if (type === 'abort') listeners.add(fn); },
        removeEventListener(type, fn) { if (type === 'abort') listeners.delete(fn); },
        abort(reason) {
          this.aborted = true;
          this.reason = reason;
          for (const fn of [...listeners]) fn();
        }
      };
    }

    (async () => {
      const out = [];

      // 1. Pre-aborted signal
      const sig1 = makeSignal();
      sig1.abort('pre');
      const r1 = addAbortSignal(sig1, new Readable({ read() {} }));
      r1.on('error', e => out.push(['r1.err', e.name, e.code, e.cause]));

      // 2. Aborted later
      const sig2 = makeSignal();
      const r2 = new Readable({ read() {}, signal: sig2 });
      r2.on('error', e => out.push(['r2.err', e.name, e.code, e.cause]));
      sig2.abort('later');

      // 3. finished with minimal signal
      const sig3 = makeSignal();
      const r3 = new Readable({ read() {} });
      finished(r3, { signal: sig3 }, e => out.push(['r3.fin', e.name, e.code, e.cause]));
      sig3.abort('fin-abort');

      // 4. pipeline with minimal signal
      const sig4 = makeSignal();
      const r4 = new Readable({ read() {} });
      const p = pipeline(r4, async (src) => { for await (const _ of src) {} }, { signal: sig4 });
      sig4.abort('pipe-abort');
      try { await p; } catch (e) { out.push(['pipe.err', e.name, e.code, e.cause]); }

      setTimeout(() => console.log(JSON.stringify(out)), 30);
    })();
  `,

  composeStreams: `
    const { Readable, Transform, Writable, compose } = require('stream');
    (async () => {
      const upper = new Transform({
        objectMode: true,
        transform(c, e, cb) { cb(null, c.toUpperCase()); }
      });
      const bang = new Transform({
        objectMode: true,
        transform(c, e, cb) { cb(null, c + '!'); }
      });
      const d = compose(upper, bang);
      const out = [];
      d.on('data', c => out.push(c));
      d.write('hi');
      d.end('yo');
      await new Promise(r => d.on('end', r));

      const r = Readable.from(['a', 'b']).compose(new Transform({
        objectMode: true,
        transform(c, e, cb) { cb(null, c + c); }
      }));
      const out2 = await r.toArray();
      console.log(JSON.stringify({ out, out2 }));
    })();
  `,

  helpersPredicatesAndHWM: `
    const {
      Readable, Writable, Duplex,
      isReadable, isErrored, isDisturbed, isDestroyed, isWritable,
      getDefaultHighWaterMark, setDefaultHighWaterMark
    } = require('stream');
    const log = [];
    const r = new Readable({ read() { this.push('x'); this.push(null); } });
    log.push(['before', isReadable(r), isErrored(r), isDisturbed(r), isDestroyed(r)]);
    r.read();
    log.push(['afterRead', isDisturbed(r)]);

    const w = new Writable({ write(c, e, cb) { cb(); } });
    log.push(['writable', isWritable(w), isErrored(w)]);
    w.destroy(new Error('fail'));
    w.on('error', () => {});
    log.push(['destroyed', isWritable(w), isErrored(w), isDestroyed(w)]);

    const origByte = getDefaultHighWaterMark(false);
    const origObj = getDefaultHighWaterMark(true);
    setDefaultHighWaterMark(false, 1024);
    setDefaultHighWaterMark(true, 8);
    const r2 = new Readable({ read() {} });
    const r3 = new Readable({ objectMode: true, read() {} });
    log.push(['hwm', origByte, origObj, r2.readableHighWaterMark, r3.readableHighWaterMark]);
    setDefaultHighWaterMark(false, origByte);
    setDefaultHighWaterMark(true, origObj);

    console.log(JSON.stringify(log));
  `,

  phase2ErrorValidation: `
    const { finished, pipeline, addAbortSignal, setDefaultHighWaterMark, Readable } = require('stream');
    const out = [];
    const check = (label, fn) => {
      try { fn(); } catch (e) { out.push([label, e.name, e.code, e.message]); }
    };
    check('finishedStream', () => finished(123, () => {}));
    check('pipelineEmpty', () => pipeline(() => {}));
    check('pipelineOne', () => pipeline(new Readable({ read(){} }), () => {}));
    check('pipelineNoCb', () => pipeline(new Readable({ read(){} }), new Readable({ read(){} })));
    check('abortSig', () => addAbortSignal(123, new Readable({ read(){} })));
    check('abortStream', () => addAbortSignal({ aborted: false, addEventListener() {} }, 123));
    check('setHwmNeg', () => setDefaultHighWaterMark(false, -1));
    check('setHwmNaN', () => setDefaultHighWaterMark(false, NaN));
    console.log(JSON.stringify(out));
  `,
};

const table = {};
for (const [name, code] of Object.entries(cases)) {
  const run = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  if (run.status !== 0 || run.stderr) {
    console.error(`Case ${name} failed:`, run.status, run.stderr);
    process.exit(1);
  }
  table[name] = {
    code: code.trim(),
    expected: JSON.parse(run.stdout),
  };
}

writeFileSync(
  new URL('pipeline.json', import.meta.url),
  `${JSON.stringify(table, null, 2)}\n`
);
console.log(`Wrote ${Object.keys(table).length} pipeline/finished test cases.`);
