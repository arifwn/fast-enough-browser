"""Tests for ``require('os')``."""

from __future__ import annotations

import errno
import json
import os
import signal
import socket
import sys

from fastenough.js.node import Runtime


def test_os_matches_platform_and_python():
    rt = Runtime(env={"HOME": "/custom/home", "TMPDIR": "/custom/tmp/"})
    rt.realm.global_object.set("osMod", rt.require_builtin("os"))
    res = json.loads(
        rt.realm.evaluate_script(
            """
            JSON.stringify({
              EOL: osMod.EOL,
              platform: osMod.platform(),
              type: osMod.type(),
              release: osMod.release(),
              arch: osMod.arch(),
              homedir: osMod.homedir(),
              tmpdir: osMod.tmpdir(),
              hostname: osMod.hostname(),
              cpusLen: osMod.cpus().length,
              cpu0: osMod.cpus()[0],
              availableParallelism: osMod.availableParallelism(),
              totalmem: osMod.totalmem(),
              freemem: osMod.freemem(),
              uptime: osMod.uptime(),
              loadavg: osMod.loadavg(),
              endianness: osMod.endianness(),
              userInfo: osMod.userInfo(),
              userInfoBuf: (() => {
                const u = osMod.userInfo({ encoding: 'buffer' });
                return [Buffer.isBuffer(u.username), Buffer.isBuffer(u.homedir)];
              })(),
              networkInterfaces: osMod.networkInterfaces(),
              devNull: osMod.devNull,
              machine: osMod.machine(),
              version: osMod.version(),
              sigint: osMod.constants.signals.SIGINT,
              enoent: osMod.constants.errno.ENOENT,
            })
            """
        )
    )
    expected_platform = {"darwin": "darwin", "win32": "win32", "cygwin": "cygwin"}.get(
        sys.platform, "linux" if sys.platform.startswith("linux") else sys.platform
    )
    assert res["EOL"] == ("\r\n" if expected_platform == "win32" else "\n")
    assert res["platform"] == expected_platform
    assert res["type"] == (
        "Windows_NT" if expected_platform == "win32" else os.uname().sysname
    )
    assert res["release"] == os.uname().release
    assert res["machine"] == os.uname().machine
    assert res["version"] == os.uname().version
    assert res["arch"] in ("x64", "arm64", "ia32", "arm", "ppc64", "s390x", "riscv64")
    assert res["homedir"] == "/custom/home"
    assert res["tmpdir"] == "/custom/tmp"
    assert res["hostname"] == socket.gethostname()
    assert res["cpusLen"] == (os.cpu_count() or 1)
    assert isinstance(res["cpu0"]["model"], str)
    assert isinstance(res["cpu0"]["speed"], (int, float))
    assert set(res["cpu0"]["times"]) == {"user", "nice", "sys", "idle", "irq"}
    assert res["availableParallelism"] >= 1
    assert res["totalmem"] > 0
    assert res["freemem"] >= 0
    assert res["uptime"] >= 0
    assert len(res["loadavg"]) == 3
    assert all(isinstance(x, (int, float)) for x in res["loadavg"])
    assert res["endianness"] == ("LE" if sys.byteorder == "little" else "BE")
    assert isinstance(res["userInfo"]["uid"], (int, float))
    assert isinstance(res["userInfo"]["username"], str)
    assert res["userInfoBuf"] == [True, True]
    assert res["networkInterfaces"] == {}
    assert res["devNull"] == os.devnull
    assert res["sigint"] == int(signal.SIGINT)
    assert res["enoent"] == errno.ENOENT


def test_os_env_rules_for_homedir_and_tmpdir():
    rt_empty_home = Runtime(env={"HOME": ""})
    rt_empty_home.realm.global_object.set("osMod", rt_empty_home.require_builtin("os"))
    assert rt_empty_home.realm.evaluate_script("osMod.homedir()") == ""
    assert rt_empty_home.realm.evaluate_script("osMod.tmpdir()") == "/tmp"

    rt_tmp = Runtime(env={"TMP": "/var/tmp/"})
    rt_tmp.realm.global_object.set("osMod", rt_tmp.require_builtin("os"))
    assert rt_tmp.realm.evaluate_script("osMod.tmpdir()") == "/var/tmp"

    rt_root = Runtime(env={"TMPDIR": "/"})
    rt_root.realm.global_object.set("osMod", rt_root.require_builtin("os"))
    assert rt_root.realm.evaluate_script("osMod.tmpdir()") == "/"

    err = rt_root.realm.evaluate_script(
        "(() => { try { osMod.userInfo('bad'); } catch (e) { return e.code; } })()"
    )
    assert err == "ERR_INVALID_ARG_TYPE"
