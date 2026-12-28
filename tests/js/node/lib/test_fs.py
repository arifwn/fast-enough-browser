"""Tests for ``require('fs')`` (synchronous API) against Node's behaviour."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

FS_ERRORS = json.loads((Path(__file__).parent / "data" / "fs_errors.json").read_text())


@pytest.fixture
def fs_runtime(tmp_path):
    rt = Runtime(cwd=str(tmp_path))
    rt.realm.global_object.set("fs", rt.require_builtin("fs"))
    return rt, tmp_path


def test_fs_exports_only_sync_api(fs_runtime):
    rt, _ = fs_runtime
    has_async = rt.realm.evaluate_script(
        "['readFile', 'writeFile', 'promises', 'watch'].some((k) => k in fs)"
    )
    assert has_async is False


def test_read_write_append_and_paths(fs_runtime):
    rt, tmp_path = fs_runtime
    file_url = (tmp_path / "url.txt").as_uri()
    res = json.loads(
        rt.realm.evaluate_script(
            f"""
            (() => {{
              fs.writeFileSync('hello.txt', 'hello');
              fs.appendFileSync('hello.txt', ' world');
              const buf = fs.readFileSync('hello.txt');
              const txt = fs.readFileSync('hello.txt', 'utf8');
              const optTxt = fs.readFileSync(Buffer.from('hello.txt'), {{ encoding: 'utf8', flag: 'r' }});

              // TypedArray and DataView writes
              fs.writeFileSync('u8.bin', new Uint8Array([1, 2, 3, 4]));
              const ab = new ArrayBuffer(4);
              new DataView(ab).setUint32(0, 0x41424344, false);
              fs.writeFileSync('dv.bin', new DataView(ab, 1, 2));

              // file: URL-shaped object
              fs.writeFileSync({{ href: {json.dumps(file_url)}, protocol: 'file:' }}, 'via-url');

              return JSON.stringify({{
                isBuffer: Buffer.isBuffer(buf),
                txt,
                optTxt,
                u8: [...fs.readFileSync('u8.bin')],
                dv: fs.readFileSync('dv.bin', 'utf8'),
                viaUrl: fs.readFileSync({{ href: {json.dumps(file_url)}, protocol: 'file:' }}, 'utf8'),
                exists: [fs.existsSync('hello.txt'), fs.existsSync('nope.txt'), fs.existsSync(123)],
              }});
            }})()
            """
        )
    )
    assert res == {
        "isBuffer": True,
        "txt": "hello world",
        "optTxt": "hello world",
        "u8": [1, 2, 3, 4],
        "dv": "BC",
        "viaUrl": "via-url",
        "exists": [True, False, False],
    }


def test_stat_lstat_fstat_and_symlinks(fs_runtime):
    rt, tmp_path = fs_runtime
    fifo_path = tmp_path / "pipe"
    os.mkfifo(fifo_path)
    res = json.loads(
        rt.realm.evaluate_script(
            """
            (() => {
              fs.writeFileSync('target.txt', 'abcde');
              fs.mkdirSync('sub');
              fs.symlinkSync('target.txt', 'link.txt');
              fs.linkSync('target.txt', 'hard.txt');

              const st = fs.statSync('link.txt');
              const lst = fs.lstatSync('link.txt');
              const fd = fs.openSync('target.txt', 'r');
              const fst = fs.fstatSync(fd);
              fs.closeSync(fd);

              const bst = fs.statSync('target.txt', { bigint: true });
              const missing = fs.statSync('missing', { throwIfNoEntry: false });
              const lmissing = fs.lstatSync('missing', { throwIfNoEntry: false });
              const pst = fs.statSync('pipe');

              return JSON.stringify({
                stFlags: [st.isFile(), st.isDirectory(), st.isSymbolicLink(), st.size],
                lstFlags: [lst.isFile(), lst.isDirectory(), lst.isSymbolicLink()],
                fstSize: fst.size,
                nlink: st.nlink,
                dates: [
                  st.atime instanceof Date,
                  st.mtime instanceof Date,
                  st.ctime instanceof Date,
                  st.birthtime instanceof Date,
                ],
                bigTypes: [typeof bst.size, typeof bst.atimeNs, bst.size.toString()],
                missing: [missing === undefined, lmissing === undefined],
                fifo: pst.isFIFO(),
                readlink: fs.readlinkSync('link.txt'),
                realpath: fs.realpathSync('link.txt'),
                realpathNative: fs.realpathSync.native('link.txt'),
                viaLinkContent: fs.readFileSync('link.txt', 'utf8'),
              });
            })()
            """
        )
    )
    real_target = str((tmp_path / "target.txt").resolve())
    assert res == {
        "stFlags": [True, False, False, 5],
        "lstFlags": [False, False, True],
        "fstSize": 5,
        "nlink": 2,
        "dates": [True, True, True, True],
        "bigTypes": ["bigint", "bigint", "5"],
        "missing": [True, True],
        "fifo": True,
        "readlink": "target.txt",
        "realpath": real_target,
        "realpathNative": real_target,
        "viaLinkContent": "abcde",
    }


def test_dirs_readdir_mkdir_mkdtemp_rm_rename_copy(fs_runtime):
    rt, _tmp_path = fs_runtime
    res = json.loads(
        rt.realm.evaluate_script(
            """
            (() => {
              const firstMade = fs.mkdirSync('a/b/c', { recursive: true, mode: 0o755 });
              const alreadyMade = fs.mkdirSync('a/b/c', { recursive: true });
              fs.writeFileSync('a/f1.txt', '1');
              fs.writeFileSync('a/b/f2.txt', '2');
              fs.symlinkSync('f1.txt', 'a/sym');

              const plain = fs.readdirSync('a').sort();
              const rec = fs.readdirSync('a', { recursive: true }).sort();
              const dirents = fs.readdirSync('a', { withFileTypes: true })
                .sort((x, y) => x.name < y.name ? -1 : 1)
                .map((d) => [d.name, d.parentPath, d.isFile(), d.isDirectory(), d.isSymbolicLink()]);
              const bufs = fs.readdirSync('a', { encoding: 'buffer' })
                .map((b) => [Buffer.isBuffer(b), b.toString()])
                .sort((x, y) => x[1] < y[1] ? -1 : 1);

              const tmp = fs.mkdtempSync('pre-');
              fs.copyFileSync('a/f1.txt', 'a/copied.txt');
              fs.renameSync('a/copied.txt', 'a/moved.txt');
              const movedContent = fs.readFileSync('a/moved.txt', 'utf8');

              fs.unlinkSync('a/moved.txt');
              fs.rmSync('does-not-exist', { force: true });
              fs.rmSync('a', { recursive: true, force: true });
              fs.rmdirSync(tmp);

              return JSON.stringify({
                firstMade,
                alreadyMade: alreadyMade === undefined,
                plain,
                rec,
                dirents,
                bufs,
                tmpPrefixOk: tmp.startsWith('pre-') && tmp.length === 10,
                movedContent,
                cleaned: [!fs.existsSync('a'), !fs.existsSync(tmp)],
              });
            })()
            """
        )
    )
    assert res == {
        "firstMade": "a",
        "alreadyMade": True,
        "plain": ["b", "f1.txt", "sym"],
        "rec": ["b", "b/c", "b/f2.txt", "f1.txt", "sym"],
        "dirents": [
            ["b", "a", False, True, False],
            ["f1.txt", "a", True, False, False],
            ["sym", "a", False, False, True],
        ],
        "bufs": [[True, "b"], [True, "f1.txt"], [True, "sym"]],
        "tmpPrefixOk": True,
        "movedContent": "1",
        "cleaned": [True, True],
    }


def test_descriptors_chmod_utimes_truncate_and_access(fs_runtime):
    rt, tmp_path = fs_runtime
    res = json.loads(
        rt.realm.evaluate_script(
            """
            (() => {
              const fd = fs.openSync('fd.txt', 'w+');
              const w1 = fs.writeSync(fd, 'hello world');
              fs.fsyncSync(fd);
              const out = Buffer.alloc(5);
              const r1 = fs.readSync(fd, out, 0, 5, 6);
              const w2 = fs.writeSync(fd, Buffer.from('!!'), 0, 2, 5);
              fs.ftruncateSync(fd, 7);
              fs.closeSync(fd);

              const afterTrunc = fs.readFileSync('fd.txt', 'utf8');
              fs.truncateSync('fd.txt', 3);
              const afterPathTrunc = fs.readFileSync('fd.txt', 'utf8');

              fs.utimesSync('fd.txt', 1700000000, 1700000100);
              const st = fs.statSync('fd.txt');
              fs.chmodSync('fd.txt', 0o640);
              const mode = fs.statSync('fd.txt').mode & 0o777;
              fs.accessSync('fd.txt', fs.constants.F_OK | fs.constants.R_OK);

              const fdNum = fs.openSync('fd2.txt', fs.constants.O_CREAT | fs.constants.O_WRONLY, 0o600);
              fs.writeSync(fdNum, 'ok');
              fs.closeSync(fdNum);

              return JSON.stringify({
                w1,
                r1,
                out: out.toString(),
                w2,
                afterTrunc,
                afterPathTrunc,
                times: [Math.round(st.atimeMs / 1000), Math.round(st.mtimeMs / 1000)],
                mode,
                fd2: fs.readFileSync('fd2.txt', 'utf8'),
              });
            })()
            """
        )
    )
    assert res == {
        "w1": 11,
        "r1": 5,
        "out": "world",
        "w2": 2,
        "afterTrunc": "hello!!",
        "afterPathTrunc": "hel",
        "times": [1700000000, 1700000100],
        "mode": 0o640,
        "fd2": "ok",
    }

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        locked = tmp_path / "locked.txt"
        locked.write_text("secret")
        locked.chmod(0)
        try:
            err = json.loads(
                rt.realm.evaluate_script(
                    """
                    (() => {
                      try { fs.accessSync('locked.txt', fs.constants.R_OK); return null; }
                      catch (e) { return JSON.stringify({ code: e.code, syscall: e.syscall }); }
                    })()
                    """
                )
            )
            assert err == {"code": "EACCES", "syscall": "access"}
        finally:
            locked.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_fs_errors_match_node_oracle(fs_runtime):
    rt, tmp_path = fs_runtime
    (tmp_path / "file.txt").write_text("hello")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "child.txt").write_text("nested")
    base = str(tmp_path)

    got = json.loads(
        rt.realm.evaluate_script(
            f"""
            (() => {{
              const base = {json.dumps(base)};
              function capture(fn) {{
                try {{
                  fn();
                  return null;
                }} catch (e) {{
                  return {{
                    code: e.code,
                    errno: e.errno,
                    syscall: e.syscall,
                    path: e.path !== undefined ? e.path.replaceAll(base, '__ROOT__') : undefined,
                    dest: e.dest !== undefined ? e.dest.replaceAll(base, '__ROOT__') : undefined,
                    message: e.message.replaceAll(base, '__ROOT__'),
                  }};
                }}
              }}
              return JSON.stringify({{
                readMissing: capture(() => fs.readFileSync('missing.txt')),
                readMissingAbs: capture(() => fs.readFileSync(base + '/missing.txt')),
                readDir: capture(() => fs.readFileSync('dir')),
                writeDir: capture(() => fs.writeFileSync('dir', 'x')),
                openWxExists: capture(() => fs.openSync('file.txt', 'wx')),
                readdirMissing: capture(() => fs.readdirSync('missing-dir')),
                readdirFile: capture(() => fs.readdirSync('file.txt')),
                statMissing: capture(() => fs.statSync('missing.txt')),
                lstatMissing: capture(() => fs.lstatSync('missing.txt')),
                rmMissing: capture(() => fs.rmSync('missing.txt')),
                rmDirNoRec: capture(() => fs.rmSync('dir')),
                rmdirMissing: capture(() => fs.rmdirSync('missing-dir')),
                rmdirNonEmpty: capture(() => fs.rmdirSync('dir')),
                rmdirFile: capture(() => fs.rmdirSync('file.txt')),
                unlinkMissing: capture(() => fs.unlinkSync('missing.txt')),
                unlinkDir: capture(() => fs.unlinkSync('dir')),
                mkdirExists: capture(() => fs.mkdirSync('dir')),
                mkdirMissingParent: capture(() => fs.mkdirSync('no-parent/sub')),
                mkdtempMissingParent: capture(() => fs.mkdtempSync('no-parent/pre-')),
                renameMissing: capture(() => fs.renameSync('missing.txt', 'dst.txt')),
                copyMissing: capture(() => fs.copyFileSync('missing.txt', 'dst.txt')),
                copyExclExists: capture(() => fs.copyFileSync('file.txt', 'file.txt', fs.constants.COPYFILE_EXCL)),
                realpathMissing: capture(() => fs.realpathSync('missing.txt')),
                realpathNativeMissing: capture(() => fs.realpathSync.native('missing.txt')),
                readlinkMissing: capture(() => fs.readlinkSync('missing.txt')),
                readlinkFile: capture(() => fs.readlinkSync('file.txt')),
                symlinkExists: capture(() => fs.symlinkSync('file.txt', 'file.txt')),
                linkMissing: capture(() => fs.linkSync('missing.txt', 'dst.txt')),
                accessMissing: capture(() => fs.accessSync('missing.txt')),
                chmodMissing: capture(() => fs.chmodSync('missing.txt', 0o644)),
                utimesMissing: capture(() => fs.utimesSync('missing.txt', 0, 0)),
                truncateMissing: capture(() => fs.truncateSync('missing.txt', 0)),
                fstatBadFd: capture(() => fs.fstatSync(99999)),
                closeBadFd: capture(() => fs.closeSync(99999)),
                readBadFd: capture(() => fs.readSync(99999, Buffer.alloc(4), 0, 4, 0)),
                writeBadFd: capture(() => fs.writeSync(99999, Buffer.alloc(4), 0, 4, 0)),
                fsyncBadFd: capture(() => fs.fsyncSync(99999)),
                ftruncateBadFd: capture(() => fs.ftruncateSync(99999, 0)),
                badFlag: capture(() => fs.openSync('file.txt', 'bogus')),
                badSchemeUrl: capture(() => fs.readFileSync({{ href: 'https://example.com/a', protocol: 'https:' }})),
                badPathType: capture(() => fs.statSync(123)),
                nullBytePath: capture(() => fs.statSync('a\\0b')),
              }});
            }})()
            """
        )
    )
    for key, expected in FS_ERRORS.items():
        actual = got[key]
        if key == "badPathType":
            # Base ERR_INVALID_ARG_TYPE formats capitalized types as "one of type".
            assert actual["code"] == expected["code"]
            assert (
                actual["message"].replace(
                    "must be one of type string, Buffer or URL",
                    "must be of type string or an instance of Buffer or URL",
                )
                == expected["message"]
            )
        elif key == "nullBytePath":
            # Node's ERR_INVALID_ARG_VALUE prints '\\x00' while JS String() keeps '\\0'.
            assert actual["code"] == expected["code"]
            assert actual["message"].startswith(
                "The argument 'path' must be a string, Uint8Array, or URL without null bytes."
            )
        else:
            assert actual == expected, key


def test_ten_megabyte_read_file_sync_is_fast(fs_runtime):
    rt, tmp_path = fs_runtime
    big = tmp_path / "ten_mb.bin"
    payload = b"0123456789abcdef" * (640 * 1024)  # 10 MiB
    big.write_bytes(payload)

    t0 = time.monotonic()
    size = rt.realm.evaluate_script("fs.readFileSync('ten_mb.bin').length")
    elapsed = time.monotonic() - t0
    assert size == float(len(payload))
    assert elapsed < 1.0
