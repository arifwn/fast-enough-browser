"""Tests for ``require('path')``, ``path/posix`` and ``path/win32``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA = json.loads((Path(__file__).parent / "data" / "path.json").read_text())


@pytest.fixture(scope="module")
def path_runtime():
    rt = Runtime(cwd=DATA["cwd"])
    rt.realm.global_object.set("path", rt.require_builtin("path"))
    rt.realm.global_object.set("pathPosix", rt.require_builtin("path/posix"))
    rt.realm.global_object.set("pathWin32", rt.require_builtin("path/win32"))
    return rt


def test_path_flavours_and_cross_links(path_runtime):
    platform = path_runtime.binding("host").get("platform")
    expected_default = "win32" if platform == "win32" else "posix"
    res = path_runtime.realm.evaluate_script(
        """
        JSON.stringify({
          defaultIsExpected: path === ("""
        + json.dumps(expected_default)
        + """ === 'win32' ? pathWin32 : pathPosix),
          posixSelf: pathPosix.posix === pathPosix && pathPosix === path.posix,
          win32Self: pathWin32.win32 === pathWin32 && pathWin32 === path.win32,
          cross: pathPosix.win32 === pathWin32 && pathWin32.posix === pathPosix,
          posixSep: [pathPosix.sep, pathPosix.delimiter],
          win32Sep: [pathWin32.sep, pathWin32.delimiter],
          makeLong: [
            pathPosix._makeLong === pathPosix.toNamespacedPath,
            pathWin32._makeLong === pathWin32.toNamespacedPath,
          ],
        })
        """
    )
    assert json.loads(res) == {
        "defaultIsExpected": True,
        "posixSelf": True,
        "win32Self": True,
        "cross": True,
        "posixSep": ["/", ":"],
        "win32Sep": ["\\", ";"],
        "makeLong": [True, True],
    }


def test_resolve_uses_runtime_cwd():
    rt = Runtime(cwd="/custom/work/dir")
    rt.realm.global_object.set("path", rt.require_builtin("path"))
    res = rt.realm.evaluate_script(
        "JSON.stringify([path.posix.resolve('sub/file'), path.win32.resolve('sub/file')])"
    )
    assert json.loads(res) == [
        "/custom/work/dir/sub/file",
        "\\custom\\work\\dir\\sub\\file",
    ]


def test_all_path_rows_match_node(path_runtime):
    realm = path_runtime.realm
    runner = realm.evaluate_script(
        """
        (rowsJson) => {
          const rows = JSON.parse(rowsJson);
          const failures = [];
          for (let i = 0; i < rows.length; i++) {
            const row = rows[i];
            const api = row.flavour === 'posix' ? pathPosix : pathWin32;
            let got;
            try {
              const args = row.args.map((a) => (a === '__UNDEF__' ? undefined : a));
              got = { result: api[row.method](...args) };
            } catch (e) {
              got = { error: { code: e.code, name: e.name, message: e.message } };
            }
            const exp = 'error' in row ? { error: row.error } : { result: row.result };
            if (JSON.stringify(got) !== JSON.stringify(exp)) {
              failures.push({ index: i, row, got, exp });
              if (failures.length >= 20) break;
            }
          }
          return JSON.stringify(failures);
        }
        """
    )
    failures = json.loads(realm.call(runner, None, json.dumps(DATA["rows"])))
    assert failures == []
