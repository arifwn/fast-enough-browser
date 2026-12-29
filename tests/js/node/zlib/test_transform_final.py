"""A Transform with its own ``_final`` still runs ``_flush``, as in Node
26.15.0.
"""

from __future__ import annotations


def test_final_does_not_replace_flush(run_js):
    out = run_js(
        "const { Transform } = require('stream');"
        "const log = [];"
        "class T extends Transform {"
        "  _transform(chunk, encoding, callback) { callback(null, chunk); }"
        "  _final(callback) { log.push('final'); callback(); }"
        "  _flush(callback) { log.push('flush'); callback(null, 'Z'); }"
        "}"
        "const stream = new T();"
        "stream.on('data', (chunk) => log.push(`data ${chunk}`));"
        "stream.on('end', () => console.log(log.join('|')));"
        "stream.end('a');"
    )
    assert out == "data a|final|flush|data Z\n"
