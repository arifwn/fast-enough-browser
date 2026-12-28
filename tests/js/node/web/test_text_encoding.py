"""Tests for global ``TextEncoder`` and ``TextDecoder`` and ``util`` re-exports."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
DATA = json.loads((DATA_DIR / "text_encoding.json").read_text(encoding="utf-8"))
SCRIPT = (DATA_DIR / "text_encoding.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def runtime():
    return Runtime()


def test_lazy_globals_and_util_reexport():
    rt = Runtime()
    res = rt.realm.evaluate_script(
        """
        (() => {
          const dEnc = Object.getOwnPropertyDescriptor(globalThis, 'TextEncoder');
          const dDec = Object.getOwnPropertyDescriptor(globalThis, 'TextDecoder');
          const lazyBefore = typeof dEnc.get === 'function' && typeof dDec.get === 'function';
          const enc = new TextEncoder();
          const dec = new TextDecoder();
          const afterEnc = Object.getOwnPropertyDescriptor(globalThis, 'TextEncoder');
          return JSON.stringify({
            lazyBefore,
            enums: [dEnc.enumerable, dDec.enumerable],
            confs: [dEnc.configurable, dDec.configurable],
            afterWritable: afterEnc.writable && !('get' in afterEnc),
            encOk: enc.encoding === 'utf-8',
            decOk: dec.encoding === 'utf-8' && !dec.fatal && !dec.ignoreBOM,
          });
        })()
        """
    )
    assert json.loads(res) == {
        "lazyBefore": True,
        "enums": [False, False],
        "confs": [True, True],
        "afterWritable": True,
        "encOk": True,
        "decOk": True,
    }


def test_util_reexports_text_encoder_and_decoder(runtime):
    res = (
        runtime.realm.evaluate_script(
            """
        (() => {
          const util = require('util');
          return JSON.stringify([
            util.TextEncoder === TextEncoder,
            util.TextDecoder === TextDecoder,
          ]);
        })()
        """
        )
        if runtime.realm.global_object.has("require")
        else None
    )
    if res is None:
        util = runtime.require_builtin("util")
        runtime.realm.global_object.set("_utilMod", util)
        res = runtime.realm.evaluate_script(
            "JSON.stringify([_utilMod.TextEncoder === TextEncoder, _utilMod.TextDecoder === TextDecoder])"
        )
    assert json.loads(res) == [True, True]


def test_matches_node_tables(runtime):
    realm = runtime.realm
    realm.evaluate_script(SCRIPT)
    got = json.loads(realm.evaluate_script("JSON.stringify(runTextEncodingCases())"))
    assert got["encoderMeta"] == DATA["encoderMeta"]
    assert got["encodeCases"] == DATA["encodeCases"]
    assert got["encodeIntoCases"] == DATA["encodeIntoCases"]
    assert got["labels"] == DATA["labels"]
    assert got["decodeCases"] == DATA["decodeCases"]
    assert got["streamCases"] == DATA["streamCases"]


def test_errors_match_node(runtime):
    realm = runtime.realm
    realm.evaluate_script(SCRIPT)
    got = json.loads(
        realm.evaluate_script("JSON.stringify(runTextEncodingCases().errors)")
    )
    for key, expected in DATA["errors"].items():
        actual = got[key]
        assert actual["err"] == expected["err"], key
        assert actual["name"] == expected["name"], key
        assert actual["code"] == expected["code"], key
        if key in ("tdBadInput",):
            assert "ArrayBuffer" in actual["message"], key
        elif key in ("teNoNew", "teEncodeThis"):
            assert actual["message"], key
        else:
            assert actual["message"] == expected["message"], key


def test_accepts_arraybuffer_typed_arrays_dataview_and_detached(runtime):
    res = runtime.realm.evaluate_script(
        """
        (() => {
          const raw = new Uint8Array([0, 0x61, 0x62, 0x63, 0x64, 0]);
          const ab = raw.slice(1, 5).buffer;
          const dv = new DataView(raw.buffer, 1, 4);
          const u16 = new Uint16Array(raw.buffer, 2, 2);
          const i8 = new Int8Array(raw.buffer, 1, 3);

          const dab = new ArrayBuffer(4);
          const du8 = new Uint8Array(dab);
          dab.transfer();

          return JSON.stringify({
            ab: new TextDecoder().decode(ab),
            dv: new TextDecoder().decode(dv),
            u16: new TextDecoder().decode(u16),
            i8: new TextDecoder().decode(i8),
            detachedAb: new TextDecoder().decode(dab),
            detachedView: new TextDecoder().decode(du8),
            encodeIntoDetached: new TextEncoder().encodeInto('hi', du8),
          });
        })()
        """
    )
    assert json.loads(res) == {
        "ab": "abcd",
        "dv": "abcd",
        "u16": "bcd\x00",
        "i8": "abc",
        "detachedAb": "",
        "detachedView": "",
        "encodeIntoDetached": {"read": 0, "written": 0},
    }
