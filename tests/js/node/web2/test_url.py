"""Tests for WHATWG ``URL`` and ``URLSearchParams`` including WPT suites."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

WPT_DIR = Path(__file__).parents[3] / "data" / "js-node" / "web"
EXPECTED_FAILURES_PATH = Path(__file__).parent / "data" / "url_expected_failures.txt"


def _load_expected_failures() -> set[str]:
    entries: set[str] = set()
    for line in EXPECTED_FAILURES_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        entries.add(stripped)
    return entries


def test_lazy_globals_and_url_exports():
    rt = Runtime()
    res = rt.run_script(
        """
        (() => {
          const dUrl = Object.getOwnPropertyDescriptor(globalThis, 'URL');
          const dUsp = Object.getOwnPropertyDescriptor(globalThis, 'URLSearchParams');
          const lazyBefore = typeof dUrl.get === 'function' && typeof dUsp.get === 'function';
          const u = new URL('https://example.com/a?x=1');
          const mod = require('url');
          const afterUrl = Object.getOwnPropertyDescriptor(globalThis, 'URL');
          return JSON.stringify({
            lazyBefore,
            enums: [dUrl.enumerable, dUsp.enumerable],
            confs: [dUrl.configurable, dUsp.configurable],
            afterWritable: afterUrl.writable && !('get' in afterUrl),
            sameCtor: mod.URL === URL && mod.URLSearchParams === URLSearchParams,
            href: u.href,
          });
        })()
        """,
        url="[eval]",
    )
    assert json.loads(res) == {
        "lazyBefore": True,
        "enums": [False, False],
        "confs": [True, True],
        "afterWritable": True,
        "sameCtor": True,
        "href": "https://example.com/a?x=1",
    }


def test_url_inspect_and_static_methods():
    rt = Runtime()
    out = rt.run_script(
        """
        (() => {
          const util = require('util');
          const u = new URL('https://a:b@example.com:8080/p?x=1#h');
          let createErr = null;
          try { URL.createObjectURL({}); } catch (e) { createErr = [e.name, e.code]; }
          let revokeErr = null;
          try { URL.revokeObjectURL(); } catch (e) { revokeErr = [e.name, e.code]; }
          URL.revokeObjectURL('blob:https://example.com/1');
          return JSON.stringify({
            inspected: util.inspect(u),
            inspectedUsp: util.inspect(new URLSearchParams('a=1&b=2')),
            createErr,
            revokeErr,
            canParseTrue: URL.canParse('/a', 'https://example.com'),
            canParseFalse: URL.canParse('not a url'),
            parseNull: URL.parse('not a url') === null,
            parseOk: URL.parse('/a', 'https://example.com').href,
          });
        })()
        """,
        url="[eval]",
    )
    got = json.loads(out)
    assert got["inspected"] == (
        "URL {\n"
        "  href: 'https://a:b@example.com:8080/p?x=1#h',\n"
        "  origin: 'https://example.com:8080',\n"
        "  protocol: 'https:',\n"
        "  username: 'a',\n"
        "  password: 'b',\n"
        "  host: 'example.com:8080',\n"
        "  hostname: 'example.com',\n"
        "  port: '8080',\n"
        "  pathname: '/p',\n"
        "  search: '?x=1',\n"
        "  searchParams: URLSearchParams { 'x' => '1' },\n"
        "  hash: '#h'\n"
        "}"
    )
    assert got["inspectedUsp"] == "URLSearchParams { 'a' => '1', 'b' => '2' }"
    assert got["createErr"] == ["TypeError", "ERR_INVALID_ARG_TYPE"]
    assert got["revokeErr"] == ["TypeError", "ERR_MISSING_ARGS"]
    assert got["canParseTrue"] is True
    assert got["canParseFalse"] is False
    assert got["parseNull"] is True
    assert got["parseOk"] == "https://example.com/a"


@pytest.mark.slow
def test_wpt_urltestdata():
    cases = [
        item
        for item in json.loads(
            (WPT_DIR / "urltestdata.json").read_text(encoding="utf-8")
        )
        if not isinstance(item, str)
    ]
    rt = Runtime()
    rt.realm.global_object.set("_wptCasesJson", json.dumps(cases))
    failures = json.loads(
        rt.realm.evaluate_script(
            """
            (() => {
              const cases = JSON.parse(_wptCasesJson);
              const fails = [];
              const fields = [
                'href', 'protocol', 'username', 'password',
                'host', 'hostname', 'port', 'pathname', 'search', 'hash',
              ];
              for (let i = 0; i < cases.length; i++) {
                const c = cases[i];
                const hasBase = c.base !== null && c.base !== undefined;
                if (c.failure) {
                  let threw = false;
                  try {
                    hasBase ? new URL(c.input, c.base) : new URL(c.input);
                  } catch (e) {
                    threw = e instanceof TypeError && e.code === 'ERR_INVALID_URL';
                  }
                  if (!threw) fails.push({ i, input: c.input, reason: 'did not fail' });
                  if ((hasBase ? URL.canParse(c.input, c.base) : URL.canParse(c.input)) !== false) {
                    fails.push({ i, input: c.input, reason: 'canParse true' });
                  }
                } else {
                  let u;
                  try {
                    u = hasBase ? new URL(c.input, c.base) : new URL(c.input);
                  } catch (e) {
                    fails.push({ i, input: c.input, reason: String(e) });
                    continue;
                  }
                  for (const f of fields) {
                    if (u[f] !== c[f]) {
                      fails.push({ i, field: f, exp: c[f], got: u[f] });
                      break;
                    }
                  }
                  if ('origin' in c && u.origin !== c.origin) {
                    fails.push({ i, field: 'origin', exp: c.origin, got: u.origin });
                  }
                }
              }
              return JSON.stringify(fails);
            })()
            """
        )
    )
    assert failures == []


@pytest.mark.slow
def test_wpt_setters():
    raw = json.loads((WPT_DIR / "setters_tests.json").read_text(encoding="utf-8"))
    rt = Runtime()
    rt.realm.global_object.set("_wptSettersJson", json.dumps(raw))
    failures = json.loads(
        rt.realm.evaluate_script(
            """
            (() => {
              const data = JSON.parse(_wptSettersJson);
              const fails = [];
              for (const prop of Object.keys(data)) {
                if (prop === 'comment') continue;
                const cases = data[prop];
                for (let i = 0; i < cases.length; i++) {
                  const c = cases[i];
                  const u = new URL(c.href);
                  u[prop] = c.new_value;
                  for (const k of Object.keys(c.expected)) {
                    if (u[k] !== c.expected[k]) {
                      fails.push({ prop, i, k, exp: c.expected[k], got: u[k] });
                    }
                  }
                }
              }
              return JSON.stringify(fails);
            })()
            """
        )
    )
    assert failures == []


@pytest.mark.slow
def test_wpt_urlsearchparams():
    expected_failures = _load_expected_failures()
    rt = Runtime()
    rt.realm.evaluate_script(
        """
        const _wptResults = [];
        function test(fn, name) {
          try {
            fn();
            _wptResults.push({ name, ok: true });
          } catch (e) {
            _wptResults.push({ name, ok: false, err: String(e) });
          }
        }
        function assert_equals(a, b, msg) {
          if (!Object.is(a, b)) {
            throw new Error(`${msg || ''} expected ${JSON.stringify(b)} got ${JSON.stringify(a)}`);
          }
        }
        function assert_not_equals(a, b, msg) {
          if (Object.is(a, b)) {
            throw new Error(`${msg || ''} unexpected equal ${JSON.stringify(a)}`);
          }
        }
        function assert_true(a, msg) {
          if (a !== true) throw new Error(`${msg || ''} expected true got ${a}`);
        }
        function assert_false(a, msg) {
          if (a !== false) throw new Error(`${msg || ''} expected false got ${a}`);
        }
        function assert_array_equals(a, b, msg) {
          if (!Array.isArray(a) || a.length !== b.length || a.some((v, i) => !Object.is(v, b[i]))) {
            throw new Error(`${msg || ''} expected ${JSON.stringify(b)} got ${JSON.stringify(a)}`);
          }
        }
        function assert_throws_js(ctor, fn, msg) {
          let threw = false;
          try { fn(); } catch (e) {
            threw = true;
            if (!(e instanceof ctor)) throw new Error(`${msg || ''} wrong error ${e}`);
          }
          if (!threw) throw new Error(`${msg || ''} did not throw`);
        }
        """
    )

    unexpected: list[str] = []
    seen_failures: set[str] = set()
    for path in sorted(WPT_DIR.glob("urlsearchparams-*.any.js")):
        rt.realm.evaluate_script("_wptResults.length = 0;")
        rt.realm.evaluate_script(path.read_text(encoding="utf-8"), url=str(path))
        results = json.loads(rt.realm.evaluate_script("JSON.stringify(_wptResults)"))
        for entry in results:
            key = f"{path.name} :: {entry['name']}"
            if not entry["ok"]:
                seen_failures.add(key)
                if key not in expected_failures:
                    unexpected.append(f"{key} -> {entry['err']}")

    assert unexpected == []
    unexpected_passes = sorted(expected_failures - seen_failures)
    assert unexpected_passes == []
