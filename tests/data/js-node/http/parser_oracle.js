// Node's own parser (llhttp) on a list of inputs: the events as JSON.
// Run by make_parser.py with --expose-internals.
'use strict';
const { HTTPParser } = require('_http_common');
const ALL = require('internal/test/binding').internalBinding('http_parser').allMethods;
function run(kind, chunks, opts = {}) {
  const p = new HTTPParser();
  const events = [];
  p.initialize(kind === 'res' ? HTTPParser.RESPONSE : HTTPParser.REQUEST, {}, opts.max || 0, 0);
  let headers = [], url = '';
  p[HTTPParser.kOnHeaders] = (h, u) => { headers.push(...h); url += u; };
  p[HTTPParser.kOnHeadersComplete] = (maj, min, h, method, u, status, msg, upgrade, keep) => {
    const all = h || headers; const uu = u === undefined ? url : u;
    events.push(['H', method === undefined ? null : ALL[method], uu, status ?? null, msg ?? null, maj, min, all, keep, upgrade]);
    headers = []; url = '';
    return opts.head ? 1 : upgrade && kind === 'res' ? 2 : 0;
  };
  p[HTTPParser.kOnBody] = (b) => {
    const t = b.toString('latin1');
    const last = events[events.length - 1];
    if (last && last[0] === 'B') last[1] += t; else events.push(['B', t]);
  };
  p[HTTPParser.kOnMessageComplete] = () => {
    if (headers.length) { events.push(['T', headers]); headers = []; }
    events.push(['C']);
  };
  for (const c of chunks) {
    const buf = Buffer.from(c, 'latin1');
    const r = p.execute(buf);
    if (r instanceof Error) { events.push(['E', r.code, r.reason, r.bytesParsed]); return events; }
    if (events.some((e) => e[0] === 'H' && e[9])) { events.push(['U', buf.toString('latin1', r)]); return events; }
  }
  if (opts.eof) { const r = p.finish(); if (r instanceof Error) events.push(['E', r.code, r.reason, r.bytesParsed]); }
  return events;
}
module.exports = run;
if (require.main === module) {
  const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));
  console.log(JSON.stringify(cases.map((c) => run(c.kind, [c.data], c))));
}
