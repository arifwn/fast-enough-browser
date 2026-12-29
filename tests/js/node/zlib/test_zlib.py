"""``node:zlib`` against the results Node 26.15.0 gives for the case scripts
of ``data/`` (``data/generate.sh``).
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import shutil
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = Path(__file__).parent / "data"


def _cases(name: str) -> dict:
    return json.loads((DATA / f"{name}.json").read_text("utf-8"))


@pytest.mark.slow
@pytest.mark.parametrize("name", ["sync", "stream", "zstd"])
def test_like_node(run_cases, name):
    if name == "zstd" and sys.version_info < (3, 14):
        pytest.skip("no compression.zstd")
    expected, got = _cases(name), run_cases(name)
    assert list(got) == list(expected)
    different = {
        case: (expected[case], got[case])
        for case in expected
        if got[case] != expected[case]
    }
    assert different == {}


_PRODUCE = """
const zlib = require('zlib');
const data = Buffer.from('some text, some more text. '.repeat(2000));
const out = {};
for (const name of ['deflate', 'gzip', 'deflateRaw']) {
  for (const level of [0, 1, 6, 9]) {
    out[name + level] = zlib[name + 'Sync'](data, { level }).toString('base64');
  }
}
if (zlib.createZstdCompress && process.versions.node) {
  try {
    out.zstd = zlib.zstdCompressSync(data).toString('base64');
  } catch {}
}
const stream = zlib.createGzip();
const parts = [];
stream.on('data', (c) => parts.push(c));
stream.on('end', () => {
  out.stream = Buffer.concat(parts).toString('base64');
  console.log(JSON.stringify(out));
});
stream.write(data.subarray(0, 100));
stream.params(1, 2, () => stream.write(data.subarray(100, 30000), () => {
  stream.flush(() => stream.end(data.subarray(30000)));
}));
"""
_DATA = b"some text, some more text. " * 2000


def _read(name: str, packed: bytes) -> bytes:
    if name.startswith("deflateRaw"):
        return zlib.decompress(packed, -15)
    if name.startswith("deflate"):
        return zlib.decompress(packed)
    if name == "zstd":
        from compression import zstd

        return zstd.decompress(packed)
    return gzip.decompress(packed)


def test_what_is_written_reads_back(run_js):
    out = json.loads(run_js(_PRODUCE))
    for name, packed in out.items():
        assert _read(name, base64.b64decode(packed)) == _DATA, name


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_node_reads_it(run_js):
    out = run_js(_PRODUCE)
    check = (
        "const zlib = require('zlib');"
        "const out = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "const data = Buffer.from('some text, some more text. '.repeat(2000));"
        "for (const [name, packed] of Object.entries(out)) {"
        "  const fn = name.startsWith('deflateRaw') ? 'inflateRawSync'"
        "    : name.startsWith('deflate') ? 'inflateSync'"
        "    : name === 'zstd' ? 'zstdDecompressSync' : 'gunzipSync';"
        "  if (!zlib[fn](Buffer.from(packed, 'base64')).equals(data))"
        "    throw new Error(name);"
        "}"
        "console.log(Object.keys(out).length);"
    )
    done = subprocess.run(
        ["node", "-e", check],
        check=False,
        input=out,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.stderr == ""
    assert int(done.stdout) == len(json.loads(out))


def test_brotli_and_the_rest_are_not_there(run_js):
    out = run_js(
        "const zlib = require('zlib');"
        "for (const name of ['brotliCompress', 'brotliCompressSync',"
        "  'createBrotliDecompress', 'BrotliCompress', 'crc32c']) {"
        "  try { zlib[name]('a'); } catch (e) { console.log(e.code, e.message); }"
        "}"
    )
    lines = out.splitlines()
    assert len(lines) == 5
    assert lines[0] == (
        "ERR_NOT_SUPPORTED_YET zlib.brotliCompress is not supported yet by fastenough.js"
    )
    assert all(line.startswith("ERR_NOT_SUPPORTED_YET ") for line in lines)


def test_without_zstd(run_js, monkeypatch):
    from fastenough.js.node.bindings import zlib as binding

    monkeypatch.setattr(binding, "zstd", None)
    out = run_js(
        "const zlib = require('zlib');"
        "for (const f of [() => zlib.createZstdCompress(),"
        "  () => zlib.zstdDecompressSync('a')]) {"
        "  try { f(); } catch (e) { console.log(e.code); }"
        "}"
    )
    assert out == "ERR_NOT_SUPPORTED_YET\nERR_NOT_SUPPORTED_YET\n"


def test_without_new_warns_once():
    out, err = io.StringIO(), io.StringIO()
    rt = Runtime(stdout=out, stderr=err, env={})
    rt.run_script(
        "const zlib = require('zlib');"
        "console.log(zlib.Gzip() instanceof zlib.Gzip,"
        " zlib.Inflate() instanceof zlib.Inflate);",
        url="[eval]",
    )
    assert rt.run_loop() == 0
    assert out.getvalue() == "true true\n"
    assert err.getvalue().count("[DEP0184]") == 1


@pytest.mark.slow
def test_pipelines_destroys_and_early_closes():
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(cwd=str(DATA), stdout=out, stderr=err, env={})
    runtime.run_script((DATA / "edges.js").read_text("utf-8"), url="[eval]")
    assert runtime.run_loop() == 0, err.getvalue()
    assert out.getvalue() == (DATA / "edges.txt").read_text("utf-8")
