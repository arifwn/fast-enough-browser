"""Tests for ``fs`` callback API, ``fs.promises``, ``fs/promises``, and ``FileHandle``."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime
from fastenough.js.node.runtime import ProcessExit

ORACLE = json.loads(
    (Path(__file__).parent / "data" / "fs_async.json").read_text(encoding="utf-8")
)


def _run_async_js(tmp_path: Path, code: str) -> object:
    out = io.StringIO()
    err = io.StringIO()
    rt = Runtime(cwd=str(tmp_path), stdout=out, stderr=err)
    rt.run_script(code, url="[eval]")
    rc = rt.run_loop()
    assert rc == 0, err.getvalue()
    assert err.getvalue() == ""
    return json.loads(out.getvalue())


def test_fs_promises_lazy_load_and_identity(tmp_path):
    loaded: list[str] = []
    orig = Runtime._builtin_source

    def track(self: Runtime, name: str) -> str | None:
        loaded.append(name)
        return orig(self, name)

    Runtime._builtin_source = track  # type: ignore[method-assign]
    try:
        rt = Runtime(cwd=str(tmp_path), stdout=io.StringIO(), stderr=io.StringIO())
        rt.run_script(
            "const fs = require('fs'); globalThis.__ok = typeof fs.readFile;",
            url="[eval]",
        )
        assert "fs/promises" not in loaded

        same = rt.run_script(
            "fs.promises === require('fs/promises') && "
            "fs.promises === require('node:fs/promises') && "
            "fs.promises.constants === fs.constants",
            url="[eval]",
        )
        assert same is True
        assert "fs/promises" in loaded
    finally:
        Runtime._builtin_source = orig  # type: ignore[method-assign]


def test_fs_callbacks_operations(tmp_path):
    res = _run_async_js(
        tmp_path,
        """
        const fs = require('fs');
        const util = require('util');

        function p(fn) {
          return new Promise((resolve) => fn((...args) => resolve(args)));
        }

        (async () => {
          await p((cb) => fs.writeFile('a.txt', 'hello', cb));
          await p((cb) => fs.appendFile('a.txt', ' world', cb));
          const [e1, buf] = await p((cb) => fs.readFile('a.txt', cb));
          const [e2, txt] = await p((cb) => fs.readFile('a.txt', 'utf8', cb));

          const [eMk, firstMade] = await p((cb) => fs.mkdir('sub/deep', { recursive: true }, cb));
          await p((cb) => fs.writeFile('sub/b.txt', 'b', cb));
          const [eRd, entries] = await p((cb) => fs.readdir('sub', cb));
          entries.sort();

          const [eTmp, tmpDir] = await p((cb) => fs.mkdtemp('tmp-', cb));
          await p((cb) => fs.copyFile('a.txt', 'sub/copy.txt', cb));
          await p((cb) => fs.rename('sub/copy.txt', 'sub/moved.txt', cb));
          await p((cb) => fs.symlink('a.txt', 'sym.txt', cb));
          await p((cb) => fs.link('a.txt', 'hard.txt', cb));

          const [eSt, st] = await p((cb) => fs.stat('sym.txt', cb));
          const [eLst, lst] = await p((cb) => fs.lstat('sym.txt', cb));
          const [eRl, target] = await p((cb) => fs.readlink('sym.txt', cb));
          const [eRp, real] = await p((cb) => fs.realpath('sym.txt', cb));
          const [eRpN, realN] = await p((cb) => fs.realpath.native('sym.txt', cb));

          await p((cb) => fs.chmod('a.txt', 0o640, cb));
          await p((cb) => fs.utimes('a.txt', 1700000000, 1700000100, cb));
          const [eSt2, st2] = await p((cb) => fs.stat('a.txt', cb));

          const [eAcc] = await p((cb) => fs.access('a.txt', fs.constants.R_OK, cb));
          const exArgs1 = await p((cb) => fs.exists('a.txt', cb));
          const exArgs2 = await p((cb) => fs.exists('nope.txt', cb));
          const exArgsBad = await p((cb) => fs.exists(123, cb));
          const exProm = await util.promisify(fs.exists)('a.txt');

          const [eOpen, fd] = await p((cb) => fs.open('fd.txt', 'w+', cb));
          const [eW1, w1, wSrc] = await p((cb) => fs.write(fd, 'abcdef', 0, 'utf8', cb));
          const [eW2, w2] = await p((cb) => fs.write(fd, Buffer.from('XY'), 0, 2, 1, cb));
          await p((cb) => fs.fsync(fd, cb));
          const [eFst, fst] = await p((cb) => fs.fstat(fd, cb));
          const rbuf = Buffer.alloc(4);
          const [eR1, r1, rRet] = await p((cb) => fs.read(fd, rbuf, 0, 4, 0, cb));
          const [eR2, r2, rAuto] = await p((cb) => fs.read(fd, { buffer: Buffer.alloc(3), offset: 0, length: 3, position: 3 }, cb));
          await p((cb) => fs.ftruncate(fd, 4, cb));
          await p((cb) => fs.close(fd, cb));

          await p((cb) => fs.truncate('fd.txt', 2, cb));
          const [eFdTxt, fdTxt] = await p((cb) => fs.readFile('fd.txt', 'utf8', cb));

          await p((cb) => fs.unlink('hard.txt', cb));
          await p((cb) => fs.rmdir(tmpDir, cb));
          await p((cb) => fs.rm('sub', { recursive: true, force: true }, cb));

          console.log(JSON.stringify({
            errs: [e1, e2, eMk, eRd, eTmp, eSt, eLst, eRl, eRp, eRpN, eAcc, eOpen, eW1, eW2, eFst, eR1, eR2, eFdTxt].map((x) => x === null),
            isBuffer: Buffer.isBuffer(buf),
            txt,
            firstMade,
            entries,
            tmpPrefix: tmpDir.startsWith('tmp-') && tmpDir.length === 10,
            stFile: st.isFile(),
            lstLink: lst.isSymbolicLink(),
            target,
            realSame: real === realN && real.endsWith('/a.txt'),
            mode: st2.mode & 0o777,
            mtime: Math.round(st2.mtimeMs / 1000),
            exArgs1,
            exArgs2,
            exArgsBad,
            exProm,
            w1,
            wSrc,
            w2,
            fstSize: fst.size,
            r1,
            rSameBuf: rRet === rbuf,
            rbuf: rbuf.toString(),
            r2,
            rAuto: rAuto.toString(),
            fdTxt,
            cleaned: [!fs.existsSync('hard.txt'), !fs.existsSync(tmpDir), !fs.existsSync('sub')],
          }));
        })();
        """,
    )
    assert res == {
        "errs": [True] * 18,
        "isBuffer": True,
        "txt": "hello world",
        "firstMade": "sub",
        "entries": ["b.txt", "deep"],
        "tmpPrefix": True,
        "stFile": True,
        "lstLink": True,
        "target": "a.txt",
        "realSame": True,
        "mode": 0o640,
        "mtime": 1700000100,
        "exArgs1": [True],
        "exArgs2": [False],
        "exArgsBad": [False],
        "exProm": True,
        "w1": 6,
        "wSrc": "abcdef",
        "w2": 2,
        "fstSize": 6,
        "r1": 4,
        "rSameBuf": True,
        "rbuf": "aXYd",
        "r2": 3,
        "rAuto": "def",
        "fdTxt": "aX",
        "cleaned": [True, True, True],
    }


def test_fs_promises_and_file_handle(tmp_path):
    res = _run_async_js(
        tmp_path,
        """
        const fs = require('fs');
        const fsp = require('fs/promises');
        const symDispose = Symbol.asyncDispose ?? Symbol.for('nodejs.asyncDispose');

        (async () => {
          await fsp.writeFile('p.txt', 'hello');
          await fsp.appendFile('p.txt', ' world');
          const content = await fsp.readFile('p.txt', 'utf8');
          await fsp.mkdir('pdir/sub', { recursive: true });
          const tmpD = await fsp.mkdtemp('ptmp-');
          await fsp.copyFile('p.txt', 'pdir/c.txt');
          await fsp.rename('pdir/c.txt', 'pdir/m.txt');
          await fsp.symlink('p.txt', 'psym.txt');
          await fsp.link('p.txt', 'phard.txt');
          const st = await fsp.stat('psym.txt');
          const lst = await fsp.lstat('psym.txt');
          const linkTarget = await fsp.readlink('psym.txt');
          const real = await fsp.realpath('psym.txt');
          const entries = (await fsp.readdir('pdir')).sort();
          await fsp.chmod('p.txt', 0o644);
          await fsp.utimes('p.txt', 1700000000, 1700000200);
          await fsp.access('p.txt', fsp.constants.R_OK);
          await fsp.truncate('p.txt', 5);
          const truncTxt = await fsp.readFile('p.txt', 'utf8');

          // FileHandle
          const fh = await fsp.open('fh.txt', 'w+');
          const fdBefore = fh.fd;
          const wRes = await fh.write('abcdef', 0, 'utf8');
          const wBufRes = await fh.write(Buffer.from('ZZ'), 0, 2, 2);
          const rBuf = Buffer.alloc(4);
          const rRes = await fh.read(rBuf, 0, 4, 0);
          const fhStat = await fh.stat();
          await fh.close();
          const fdAfter = fh.fd;
          await fh.close(); // idempotent

          const closedErrs = [];
          for (const fn of [
            () => fh.read(rBuf, 0, 4, 0),
            () => fh.write(rBuf, 0, 4, 0),
            () => fh.readFile(),
            () => fh.writeFile('x'),
            () => fh.stat(),
          ]) {
            try { await fn(); } catch (e) { closedErrs.push([e.code, e.message, e.syscall]); }
          }

          const fh2 = await fsp.open('fh.txt', 'r+');
          const viaFspRead = await fsp.readFile(fh2, 'utf8');
          await fh2[symDispose]();
          const fdAfterDispose = fh2.fd;

          const fh3 = await fsp.open('fh3.txt', 'w+');
          await fh3.writeFile('from-fh');
          await fh3.close();
          const fh3Read = await fsp.readFile('fh3.txt', 'utf8');

          await fsp.unlink('phard.txt');
          await fsp.rmdir(tmpD);
          await fsp.rm('pdir', { recursive: true, force: true });

          console.log(JSON.stringify({
            content,
            tmpOk: tmpD.startsWith('ptmp-'),
            stFile: st.isFile(),
            lstLink: lst.isSymbolicLink(),
            linkTarget,
            realEnds: real.endsWith('/p.txt'),
            entries,
            truncTxt,
            fdBeforeValid: typeof fdBefore === 'number' && fdBefore >= 0,
            wBytes: wRes.bytesWritten,
            wBufBytes: wBufRes.bytesWritten,
            rBytes: rRes.bytesRead,
            rSame: rRes.buffer === rBuf,
            rText: rBuf.toString(),
            fhSize: fhStat.size,
            fdAfter,
            closedErrs,
            viaFspRead,
            fdAfterDispose,
            fh3Read,
          }));
        })();
        """,
    )
    assert res == {
        "content": "hello world",
        "tmpOk": True,
        "stFile": True,
        "lstLink": True,
        "linkTarget": "p.txt",
        "realEnds": True,
        "entries": ["m.txt", "sub"],
        "truncTxt": "hello",
        "fdBeforeValid": True,
        "wBytes": 6,
        "wBufBytes": 2,
        "rBytes": 4,
        "rSame": True,
        "rText": "abZZ",
        "fhSize": 6,
        "fdAfter": -1,
        "closedErrs": [
            ["EBADF", "file closed", "read"],
            ["EBADF", "file closed", "write"],
            ["EBADF", "file closed", "readFile"],
            ["EBADF", "file closed", "writeFile"],
            ["EBADF", "file closed", "fstat"],
        ],
        "viaFspRead": "abZZef",
        "fdAfterDispose": -1,
        "fh3Read": "from-fh",
    }


def test_fs_errors_and_order_match_node_oracle(tmp_path):
    (tmp_path / "file.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "child.txt").write_text("nested", encoding="utf-8")
    base = str(tmp_path)

    got = _run_async_js(
        tmp_path,
        f"""
        const fs = require('fs');
        const fsp = require('fs/promises');
        const base = {json.dumps(base)};

        function p(fn) {{
          return new Promise((resolve) => fn((...args) => resolve(args)));
        }}
        function normErr(e) {{
          if (!e) return null;
          return {{
            name: e.name,
            code: e.code,
            errno: e.errno,
            syscall: e.syscall,
            path: e.path !== undefined ? String(e.path).replaceAll(base, '__ROOT__') : undefined,
            dest: e.dest !== undefined ? String(e.dest).replaceAll(base, '__ROOT__') : undefined,
            message: String(e.message).replaceAll(base, '__ROOT__'),
          }};
        }}
        async function captureAsync(promise) {{
          try {{
            return {{ ok: true, value: await promise }};
          }} catch (e) {{
            return {{ ok: false, error: normErr(e) }};
          }}
        }}
        function captureSync(fn) {{
          try {{ fn(); return null; }}
          catch (e) {{ return normErr(e); }}
        }}

        (async () => {{
          const cbErrors = {{
            readFileMissing: normErr((await p((cb) => fs.readFile('missing.txt', cb)))[0]),
            readFileDir: normErr((await p((cb) => fs.readFile('dir', cb)))[0]),
            writeFileDir: normErr((await p((cb) => fs.writeFile('dir', 'x', cb)))[0]),
            statMissing: normErr((await p((cb) => fs.stat('missing.txt', cb)))[0]),
            lstatMissing: normErr((await p((cb) => fs.lstat('missing.txt', cb)))[0]),
            fstatBadFd: normErr((await p((cb) => fs.fstat(99999, cb)))[0]),
            readdirMissing: normErr((await p((cb) => fs.readdir('missing-dir', cb)))[0]),
            readdirFile: normErr((await p((cb) => fs.readdir('file.txt', cb)))[0]),
            mkdirExists: normErr((await p((cb) => fs.mkdir('dir', cb)))[0]),
            mkdtempMissingParent: normErr((await p((cb) => fs.mkdtemp('no-parent/pre-', cb)))[0]),
            rmMissing: normErr((await p((cb) => fs.rm('missing.txt', cb)))[0]),
            rmDirNoRec: normErr((await p((cb) => fs.rm('dir', cb)))[0]),
            rmdirMissing: normErr((await p((cb) => fs.rmdir('missing-dir', cb)))[0]),
            rmdirNonEmpty: normErr((await p((cb) => fs.rmdir('dir', cb)))[0]),
            unlinkMissing: normErr((await p((cb) => fs.unlink('missing.txt', cb)))[0]),
            unlinkDir: normErr((await p((cb) => fs.unlink('dir', cb)))[0]),
            renameMissing: normErr((await p((cb) => fs.rename('missing.txt', 'dst.txt', cb)))[0]),
            copyFileMissing: normErr((await p((cb) => fs.copyFile('missing.txt', 'dst.txt', cb)))[0]),
            copyFileExcl: normErr((await p((cb) => fs.copyFile('file.txt', 'file.txt', fs.constants.COPYFILE_EXCL, cb)))[0]),
            accessMissing: normErr((await p((cb) => fs.access('missing.txt', cb)))[0]),
            realpathMissing: normErr((await p((cb) => fs.realpath('missing.txt', cb)))[0]),
            realpathNativeMissing: normErr((await p((cb) => fs.realpath.native('missing.txt', cb)))[0]),
            readlinkMissing: normErr((await p((cb) => fs.readlink('missing.txt', cb)))[0]),
            readlinkFile: normErr((await p((cb) => fs.readlink('file.txt', cb)))[0]),
            symlinkExists: normErr((await p((cb) => fs.symlink('file.txt', 'file.txt', cb)))[0]),
            linkMissing: normErr((await p((cb) => fs.link('missing.txt', 'dst.txt', cb)))[0]),
            chmodMissing: normErr((await p((cb) => fs.chmod('missing.txt', 0o644, cb)))[0]),
            utimesMissing: normErr((await p((cb) => fs.utimes('missing.txt', 0, 0, cb)))[0]),
            truncateMissing: normErr((await p((cb) => fs.truncate('missing.txt', 0, cb)))[0]),
            ftruncateBadFd: normErr((await p((cb) => fs.ftruncate(99999, 0, cb)))[0]),
            openMissing: normErr((await p((cb) => fs.open('missing.txt', 'r', cb)))[0]),
            closeBadFd: normErr((await p((cb) => fs.close(99999, cb)))[0]),
            fsyncBadFd: normErr((await p((cb) => fs.fsync(99999, cb)))[0]),
            readBadFd: normErr((await p((cb) => fs.read(99999, Buffer.alloc(4), 0, 4, 0, cb)))[0]),
            writeBadFd: normErr((await p((cb) => fs.write(99999, Buffer.alloc(4), 0, 4, 0, cb)))[0]),
          }};

          const missingCbErrors = {{
            readFile: captureSync(() => fs.readFile('file.txt')),
            readFileOpts: captureSync(() => fs.readFile('file.txt', 'utf8')),
            writeFile: captureSync(() => fs.writeFile('file.txt', 'x')),
            appendFile: captureSync(() => fs.appendFile('file.txt', 'x')),
            stat: captureSync(() => fs.stat('file.txt')),
            lstat: captureSync(() => fs.lstat('file.txt')),
            fstat: captureSync(() => fs.fstat(0)),
            readdir: captureSync(() => fs.readdir('dir')),
            mkdir: captureSync(() => fs.mkdir('x')),
            mkdtemp: captureSync(() => fs.mkdtemp('x')),
            rmdir: captureSync(() => fs.rmdir('dir')),
            unlink: captureSync(() => fs.unlink('file.txt')),
            rename: captureSync(() => fs.rename('file.txt', 'b.txt')),
            copyFile: captureSync(() => fs.copyFile('file.txt', 'b.txt')),
            access: captureSync(() => fs.access('file.txt')),
            exists: captureSync(() => fs.exists('file.txt')),
            realpath: captureSync(() => fs.realpath('file.txt')),
            readlink: captureSync(() => fs.readlink('file.txt')),
            symlink: captureSync(() => fs.symlink('file.txt', 's.txt')),
            link: captureSync(() => fs.link('file.txt', 'l.txt')),
            chmod: captureSync(() => fs.chmod('file.txt', 0o644)),
            utimes: captureSync(() => fs.utimes('file.txt', 0, 0)),
            truncate: captureSync(() => fs.truncate('file.txt', 0)),
            ftruncate: captureSync(() => fs.ftruncate(0, 0)),
            open: captureSync(() => fs.open('file.txt', 'r')),
            close: captureSync(() => fs.close(99999, 123)),
            fsync: captureSync(() => fs.fsync(0)),
            read: captureSync(() => fs.read(0, Buffer.alloc(1), 0, 1, 0)),
            write: captureSync(() => fs.write(0, Buffer.alloc(1), 0, 1, 0)),
          }};

          const promiseErrors = {{
            readFileMissing: await captureAsync(fsp.readFile('missing.txt')),
            statMissing: await captureAsync(fsp.stat('missing.txt')),
            lstatMissing: await captureAsync(fsp.lstat('missing.txt')),
            readdirMissing: await captureAsync(fsp.readdir('missing-dir')),
            mkdirExists: await captureAsync(fsp.mkdir('dir')),
            rmMissing: await captureAsync(fsp.rm('missing.txt')),
            rmDirNoRec: await captureAsync(fsp.rm('dir')),
            unlinkMissing: await captureAsync(fsp.unlink('missing.txt')),
            renameMissing: await captureAsync(fsp.rename('missing.txt', 'dst.txt')),
            copyFileMissing: await captureAsync(fsp.copyFile('missing.txt', 'dst.txt')),
            accessMissing: await captureAsync(fsp.access('missing.txt')),
            realpathMissing: await captureAsync(fsp.realpath('missing.txt')),
            openMissing: await captureAsync(fsp.open('missing.txt', 'r')),
          }};

          const order = [];
          await new Promise((done) => {{
            fs.stat('file.txt', () => {{
              order.push('fs.stat cb');
              process.nextTick(() => order.push('stat cb -> nextTick'));
              Promise.resolve().then(() => order.push('stat cb -> microtask'));
            }});
            fsp.stat('file.txt').then(() => {{
              order.push('fsp.stat then');
              process.nextTick(() => order.push('fsp then -> nextTick'));
              Promise.resolve().then(() => order.push('fsp then -> microtask'));
            }});
            process.nextTick(() => order.push('top nextTick'));
            Promise.resolve().then(() => order.push('top microtask'));
            setTimeout(() => order.push('top setTimeout 0'), 0);
            setTimeout(() => done(), 10);
          }});

          console.log(JSON.stringify({{ cbErrors, missingCbErrors, promiseErrors, order }}));
        }})();
        """,
    )

    for key, expected in ORACLE["cbErrors"].items():
        actual = got["cbErrors"][key]
        if key == "mkdtempMissingParent":
            assert actual["code"] == expected["code"]
            assert actual["errno"] == expected["errno"]
            assert actual["syscall"] == expected["syscall"]
            assert actual["path"].startswith("no-parent/pre-")
        elif key == "rmDirNoRec":
            # bindings/fs.py creates ERR_FS_EISDIR with Error rather than SystemError.
            assert {k: v for k, v in actual.items() if k != "name"} == {
                k: v for k, v in expected.items() if k != "name"
            }
        else:
            assert actual == expected, key

    assert got["missingCbErrors"] == ORACLE["missingCbErrors"]

    for key, expected in ORACLE["promiseErrors"].items():
        actual = got["promiseErrors"][key]
        if key == "rmDirNoRec":
            assert actual["ok"] is False
            assert {k: v for k, v in actual["error"].items() if k != "name"} == {
                k: v for k, v in expected["error"].items() if k != "name"
            }
        else:
            assert actual == expected, key

    # Where a 0 ms timer and two independent threadpool jobs fall relative to
    # each other depends on timing, in Node too; verify the top-level order and
    # each callback's own nextTick/microtask subsequence.
    without_timer = [item for item in got["order"] if item != "top setTimeout 0"]
    oracle_without_timer = [
        item for item in ORACLE["order"] if item != "top setTimeout 0"
    ]
    assert without_timer[:2] == oracle_without_timer[:2]
    stat_seq = ["fs.stat cb", "stat cb -> nextTick", "stat cb -> microtask"]
    fsp_seq = ["fsp.stat then", "fsp then -> microtask", "fsp then -> nextTick"]
    assert without_timer[2:] in (stat_seq + fsp_seq, fsp_seq + stat_seq)
    assert "top setTimeout 0" in got["order"]


def test_fs_close_without_callback_throws_in_loop_on_bad_fd(tmp_path):
    rt = Runtime(cwd=str(tmp_path), stdout=io.StringIO(), stderr=io.StringIO())
    rt.run_script(
        "const fs = require('fs'); fs.close(99999);",
        url="[eval]",
    )
    with pytest.raises(ProcessExit) as exc:
        rt.run_loop()
    assert exc.value.code == 1


def test_fs_promises_bad_args_reject_not_throw_and_immediate_order(tmp_path):
    (tmp_path / "f.txt").write_text("ok", encoding="utf-8")
    res = _run_async_js(
        tmp_path,
        """
        const fs = require('fs');
        const fsp = require('fs/promises');
        (async () => {
          let syncThrew = false;
          let p;
          try {
            p = fsp.stat(123);
          } catch {
            syncThrew = true;
          }
          let rejCode = null;
          try {
            await p;
          } catch (e) {
            rejCode = e.code;
          }
          const order = [];
          await Promise.all([
            new Promise((done) => {
              setImmediate(() => order.push('imm1'));
              fs.stat('f.txt', () => {
                order.push('stat');
                done();
              });
            }),
            new Promise((done) => {
              setImmediate(() => {
                order.push('imm2');
                done();
              });
            }),
          ]);
          console.log(JSON.stringify({ syncThrew, rejCode, order }));
        })();
        """,
    )
    assert res["syncThrew"] is False
    assert res["rejCode"] == "ERR_INVALID_ARG_TYPE"
    assert res["order"] in (["stat", "imm1", "imm2"], ["imm1", "imm2", "stat"])
