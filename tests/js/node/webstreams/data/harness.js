// Shared by the case scripts here: each script fills `cases` with async
// functions and ends with `run()`, which prints one JSON object with what
// each case logged. Load order is the order of the cases.
'use strict';

const cases = Object.create(null);

function error(e) {
  if (e === null || typeof e !== 'object') return ['value', String(e)];
  return [e.constructor.name, e.code === undefined ? null : e.code, e.message];
}

function thrown(fn) {
  try {
    fn();
    return 'no error';
  } catch (e) {
    return error(e);
  }
}

async function rejected(promise) {
  try {
    await promise;
    return 'no error';
  } catch (e) {
    return error(e);
  }
}

async function run() {
  const out = {};
  for (const name of Object.keys(cases)) {
    const log = [];
    try {
      await cases[name]((...values) => log.push(values));
    } catch (e) {
      log.push(['uncaught', error(e), String(e?.stack)]);
    }
    out[name] = log;
  }
  console.log(JSON.stringify(out, (key, value) =>
    value === undefined ? '<undefined>' : value, 1));
}
