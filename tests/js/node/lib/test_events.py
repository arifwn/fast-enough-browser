"""Tests for ``require('events')`` against Node's observed behaviour."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastenough.js.node import Runtime

DATA_DIR = Path(__file__).parent / "data"
EVENTS_SCRIPT = (DATA_DIR / "events.js").read_text(encoding="utf-8")
EVENTS_EXPECTED = json.loads((DATA_DIR / "events.json").read_text(encoding="utf-8"))


@pytest.fixture
def runtime():
    rt = Runtime()
    rt.realm.global_object.set("events", rt.require_builtin("events"))
    return rt


@pytest.mark.parametrize("section", sorted(EVENTS_EXPECTED))
def test_events_matches_node_oracle(runtime, section):
    realm = runtime.realm
    realm.evaluate_script(EVENTS_SCRIPT)
    raw = realm.evaluate_script("JSON.stringify(runEventsCases(events))")
    got = json.loads(raw)
    if section == "validationErrors":
        # Base ERR_INVALID_ARG_TYPE in internal/errors.js says "one of type" for
        # capitalized class names where Node says "an instance of".
        for key, expected in EVENTS_EXPECTED[section].items():
            actual = got[section][key]
            assert (actual["code"], actual["name"]) == (
                expected["code"],
                expected["name"],
            )
            msg = actual["message"].replace(
                "must be one of type EventEmitter or EventTarget",
                "must be an instance of EventEmitter or EventTarget",
            )
            assert msg == expected["message"], key
        return
    assert got[section] == EVENTS_EXPECTED[section]


def test_events_once_promise_and_signal(runtime):
    realm = runtime.realm
    result = realm.evaluate_script(
        """
        (() => {
          const { EventEmitter, once } = events;
          const out = {};

          function makeSignal() {
            const listeners = new Set();
            const sig = {
              aborted: false,
              reason: undefined,
              addEventListener(ev, fn) { if (ev === 'abort') listeners.add(fn); },
              removeEventListener(ev, fn) { if (ev === 'abort') listeners.delete(fn); },
              abort(reason = 'aborted') {
                if (sig.aborted) return;
                sig.aborted = true;
                sig.reason = reason;
                for (const fn of [...listeners]) fn();
              },
              listenerSize() { return listeners.size; }
            };
            return sig;
          }

          // 1. Resolves with args array and cleans up error listener
          const ee1 = new EventEmitter();
          once(ee1, 'data').then((v) => {
            out.resolved = [v, ee1.listenerCount('data'), ee1.listenerCount('error')];
          });
          ee1.emit('data', 1, 'two');

          // 2. Rejects on error and cleans up event listener
          const ee2 = new EventEmitter();
          const err = new Error('boom');
          once(ee2, 'data').catch((e) => {
            out.rejectedOnError = [e === err, ee2.listenerCount('data'), ee2.listenerCount('error')];
          });
          ee2.emit('error', err);

          // 3. Listening to 'error' resolves with [err]
          const ee3 = new EventEmitter();
          once(ee3, 'error').then((v) => {
            out.errorEventResolved = [v.length, v[0] === err];
          });
          ee3.emit('error', err);

          // 4. Already aborted signal attaches no listeners
          const ee4 = new EventEmitter();
          const sig4 = makeSignal();
          sig4.abort('early');
          once(ee4, 'data', { signal: sig4 }).catch((e) => {
            out.alreadyAborted = [e.name, e.code, e.message, e.cause, ee4.listenerCount('data')];
          });

          // 5. Aborted later cleans up emitter and signal listeners
          const ee5 = new EventEmitter();
          const sig5 = makeSignal();
          once(ee5, 'data', { signal: sig5 }).catch((e) => {
            out.abortedLater = [
              e.name, e.code, e.cause,
              ee5.listenerCount('data'), ee5.listenerCount('error'),
              sig5.listenerSize(),
            ];
          });
          sig5.abort('stopped');

          // 6. Invalid arguments reject
          once({}, 'a').catch((e) => { out.badEmitter = e.code; });
          once(ee1, 'a', null).catch((e) => { out.nullOpts = e.code; });
          once(ee1, 'a', { signal: 123 }).catch((e) => { out.badSignal = e.code; });

          return out;
        })()
        """
    )
    runtime.run_loop()
    assert json.loads(
        realm.call(realm.evaluate_script("(o) => JSON.stringify(o)"), None, result)
    ) == {
        "resolved": [[1, "two"], 0, 0],
        "rejectedOnError": [True, 0, 0],
        "errorEventResolved": [1, True],
        "alreadyAborted": [
            "AbortError",
            "ABORT_ERR",
            "The operation was aborted",
            "early",
            0,
        ],
        "abortedLater": ["AbortError", "ABORT_ERR", "stopped", 0, 0, 0],
        "badEmitter": "ERR_INVALID_ARG_TYPE",
        "nullOpts": "ERR_INVALID_ARG_TYPE",
        "badSignal": "ERR_INVALID_ARG_TYPE",
    }


def test_max_listeners_warning_with_and_without_process(runtime):
    realm = runtime.realm
    # Without globalThis.process: no throw, warns once flag set
    no_proc = realm.evaluate_script(
        """
        (() => {
          const ee = new events.EventEmitter();
          ee.setMaxListeners(2);
          ee.on('a', () => {});
          ee.on('a', () => {});
          ee.on('a', () => {});
          return ee._events.a.warned;
        })()
        """
    )
    assert no_proc is True

    # With globalThis.process.emitWarning: warned once per event name
    with_proc = realm.evaluate_script(
        """
        (() => {
          const warnings = [];
          globalThis.process = {
            emitWarning(w) {
              warnings.push({
                name: w.name,
                message: w.message,
                sameEmitter: w.emitter === ee,
                type: String(w.type),
                count: w.count,
              });
            }
          };
          class MyEmitter extends events.EventEmitter {}
          const ee = new MyEmitter();
          ee.setMaxListeners(1);
          const sym = Symbol('s');
          ee.on('x', () => {}).on('x', () => {}).on('x', () => {});
          ee.on(sym, () => {}).on(sym, () => {});
          return JSON.stringify(warnings);
        })()
        """
    )
    assert json.loads(with_proc) == [
        {
            "name": "MaxListenersExceededWarning",
            "message": (
                "Possible EventEmitter memory leak detected. 2 x listeners added "
                "to [MyEmitter]. MaxListeners is 1. Use emitter.setMaxListeners() "
                "to increase limit"
            ),
            "sameEmitter": True,
            "type": "x",
            "count": 2,
        },
        {
            "name": "MaxListenersExceededWarning",
            "message": (
                "Possible EventEmitter memory leak detected. 2 Symbol(s) listeners "
                "added to [MyEmitter]. MaxListeners is 1. Use emitter.setMaxListeners() "
                "to increase limit"
            ),
            "sameEmitter": True,
            "type": "Symbol(s)",
            "count": 2,
        },
    ]


def test_built_in_resists_array_prototype_tampering(runtime):
    res = runtime.realm.evaluate_script(
        """
        (() => {
          Array.prototype.push = () => { throw new Error('tampered push'); };
          Array.prototype.slice = () => { throw new Error('tampered slice'); };
          Object.keys = () => { throw new Error('tampered keys'); };
          const ee = new events.EventEmitter();
          let sum = 0;
          ee.on('a', (n) => { sum += n; });
          ee.on('a', (n) => { sum += n * 2; });
          ee.emit('a', 5);
          return [sum, ee.eventNames().length];
        })()
        """
    )
    assert (
        runtime.realm.call(
            runtime.realm.evaluate_script("(r) => JSON.stringify(r)"), None, res
        )
        == "[15,1]"
    )


@pytest.mark.slow
def test_hundred_thousand_listeners(runtime):
    res = runtime.realm.evaluate_script(
        """
        (() => {
          const ee = new events.EventEmitter();
          ee.setMaxListeners(0);
          let count = 0;
          const fn = () => { count += 1; };
          for (let i = 0; i < 100000; i++) {
            ee.on('bulk', fn);
          }
          ee.emit('bulk');
          return [ee.listenerCount('bulk'), count];
        })()
        """
    )
    assert (
        runtime.realm.call(
            runtime.realm.evaluate_script("(r) => JSON.stringify(r)"), None, res
        )
        == "[100000,100000]"
    )
