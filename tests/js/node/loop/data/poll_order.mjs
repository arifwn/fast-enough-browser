// Generates expected event loop ordering guarantees from Node.
// Run: node tests/js/node/loop/data/poll_order.mjs > tests/js/node/loop/data/poll_order.json
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

const selfPath = fileURLToPath(import.meta.url);

async function runCase(fn) {
  const log = [];
  await new Promise((resolve) => fn(log, resolve));
  return log;
}

const results = {};

results.immediateBeforeTimerInIo = await runCase((log, done) => {
  fs.readFile(selfPath, () => {
    log.push('io');
    setTimeout(() => {
      log.push('timeout');
      done();
    }, 0);
    setImmediate(() => {
      log.push('immediate');
    });
  });
});

results.nextTickAndMicrotaskInIo = await runCase((log, done) => {
  fs.readFile(selfPath, () => {
    log.push('io');
    Promise.resolve().then(() => {
      log.push('micro1');
      process.nextTick(() => log.push('tickFromMicro'));
    }).then(() => log.push('micro2'));
    process.nextTick(() => {
      log.push('tick1');
      process.nextTick(() => log.push('tick2'));
    });
    setImmediate(() => {
      log.push('immediate');
      process.nextTick(() => log.push('tickInImmediate'));
    });
    setTimeout(() => {
      log.push('timeout');
      done();
    }, 0);
  });
});

results.nestedImmediateInIo = await runCase((log, done) => {
  fs.readFile(selfPath, () => {
    log.push('io');
    setImmediate(() => {
      log.push('imm1');
      process.nextTick(() => log.push('tickInImm1'));
      setImmediate(() => {
        log.push('imm2');
        done();
      });
    });
  });
});

process.stdout.write(JSON.stringify(results, null, 2) + '\n');
