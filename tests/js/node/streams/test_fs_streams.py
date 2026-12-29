"""Tests for ``fs.createReadStream``, ``fs.createWriteStream``,
``fs.ReadStream`` and ``fs.WriteStream``.
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

from fastenough.js.node.runtime import Runtime


def _run(code: str, cwd: Path) -> object:
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(cwd=str(cwd), stdout=out, stderr=err, env={})
    rt.run_script(code, url="[eval]")
    status = rt.run_loop()
    assert status == 0, err.getvalue()
    assert err.getvalue() == ""
    return json.loads(out.getvalue())


def test_write_and_read_stream_events_and_slice(tmp_path: Path) -> None:
    target = tmp_path / "sample.txt"
    res = _run(
        f"""
        const fs = require('fs');
        const {{ Writable, Readable }} = require('stream');
        const log = [];
        const ws = fs.createWriteStream({json.dumps(str(target))});
        log.push(['wsInstance', ws instanceof Writable, ws instanceof fs.WriteStream]);
        ws.on('open', fd => log.push(['ws.open', typeof fd]));
        ws.on('ready', () => log.push(['ws.ready']));
        ws.on('finish', () => log.push(['ws.finish', ws.bytesWritten]));
        ws.on('close', () => {{
          log.push(['ws.close']);
          const rs = fs.createReadStream({json.dumps(str(target))}, {{
            start: 2,
            end: 5,
            highWaterMark: 2,
            encoding: 'utf8',
          }});
          log.push(['rsInstance', rs instanceof Readable, rs instanceof fs.ReadStream]);
          rs.on('open', fd => log.push(['rs.open', typeof fd]));
          rs.on('ready', () => log.push(['rs.ready']));
          rs.on('data', c => log.push(['rs.data', c]));
          rs.on('end', () => log.push(['rs.end', rs.bytesRead]));
          rs.on('close', () => {{
            log.push(['rs.close']);
            console.log(JSON.stringify(log));
          }});
        }});
        ws.cork();
        ws.write('0123');
        ws.write('4567');
        ws.uncork();
        ws.end('89');
        """,
        tmp_path,
    )
    assert target.read_text(encoding="utf-8") == "0123456789"
    assert res == [
        ["wsInstance", True, True],
        ["ws.open", "number"],
        ["ws.ready"],
        ["ws.finish", 10],
        ["ws.close"],
        ["rsInstance", True, True],
        ["rs.open", "number"],
        ["rs.ready"],
        ["rs.data", "23"],
        ["rs.data", "45"],
        ["rs.end", 4],
        ["rs.close"],
    ]


def test_fs_stream_pipeline_with_hash(tmp_path: Path) -> None:
    src = tmp_path / "src.bin"
    dst = tmp_path / "dst.bin"
    payload = b"fastenough streams " * 5000
    src.write_bytes(payload)
    expected_hex = hashlib.sha256(payload).hexdigest()

    res = _run(
        f"""
        const fs = require('fs');
        const crypto = require('crypto');
        const {{ pipeline }} = require('stream/promises');
        (async () => {{
          const hash = crypto.createHash('sha256');
          let digest = '';
          hash.on('data', d => {{ digest += d.toString('hex'); }});
          await pipeline(
            fs.createReadStream({json.dumps(str(src))}, {{ highWaterMark: 4096 }}),
            fs.createWriteStream({json.dumps(str(dst))}, {{ highWaterMark: 4096 }})
          );
          await pipeline(
            fs.createReadStream({json.dumps(str(dst))}),
            hash
          );
          console.log(JSON.stringify({{ digest }}));
        }})();
        """,
        tmp_path,
    )
    assert res == {"digest": expected_hex}
    assert dst.read_bytes() == payload


def test_fs_stream_fd_autoclose_and_errors(tmp_path: Path) -> None:
    f = tmp_path / "data.txt"
    f.write_text("abcdef", encoding="utf-8")
    missing = tmp_path / "missing.txt"
    res = _run(
        f"""
        const fs = require('fs');
        const out = {{}};

        const errs = [];
        for (const fn of [
          () => fs.createReadStream(123),
          () => fs.createReadStream('x', {{ start: -1 }}),
          () => fs.createReadStream('x', {{ start: 5, end: 2 }}),
          () => fs.createWriteStream(123),
          () => fs.createWriteStream('x', {{ start: -1 }}),
        ]) {{
          try {{ fn(); }} catch (e) {{ errs.push(e.code); }}
        }}
        out.errs = errs;

        const rsMissing = fs.createReadStream({json.dumps(str(missing))});
        rsMissing.on('error', e => {{ out.enoent = [e.code, e.syscall]; }});
        rsMissing.on('close', () => {{ out.missingClosed = true; }});

        const rsKeep = fs.createReadStream({json.dumps(str(f))}, {{ autoClose: false }});
        const chunks = [];
        rsKeep.on('data', c => chunks.push(c.toString()));
        rsKeep.on('end', () => {{
          out.keepEnd = [chunks.join(''), rsKeep.closed, typeof rsKeep.fd];
          rsKeep.close(() => {{
            out.keepAfterClose = rsKeep.fd;
            const fd = fs.openSync({json.dumps(str(f))}, 'r');
            const rsFd = fs.createReadStream(null, {{ fd, start: 2, end: 4 }});
            let got = '';
            rsFd.on('data', c => {{ got += c.toString(); }});
            rsFd.on('close', () => {{
              out.fromFd = got;
              console.log(JSON.stringify(out));
            }});
          }});
        }});
        """,
        tmp_path,
    )
    assert res == {
        "errs": [
            "ERR_INVALID_ARG_TYPE",
            "ERR_OUT_OF_RANGE",
            "ERR_OUT_OF_RANGE",
            "ERR_INVALID_ARG_TYPE",
            "ERR_OUT_OF_RANGE",
        ],
        "enoent": ["ENOENT", "open"],
        "missingClosed": True,
        "keepEnd": ["abcdef", False, "number"],
        "keepAfterClose": None,
        "fromFd": "cde",
    }


def test_requiring_fs_does_not_load_stream(tmp_path: Path) -> None:
    loaded: list[str] = []
    orig = Runtime._builtin_source

    def track(self: Runtime, name: str) -> str | None:
        loaded.append(name)
        return orig(self, name)

    Runtime._builtin_source = track  # type: ignore[method-assign]
    try:
        rt = Runtime(cwd=str(tmp_path), stdout=io.StringIO(), stderr=io.StringIO())
        rt.run_script("const fs = require('fs'); fs.existsSync('.');", url="[eval]")
        assert "stream" not in loaded
        assert "internal/fs/streams" not in loaded
    finally:
        Runtime._builtin_source = orig  # type: ignore[method-assign]
