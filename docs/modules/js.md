# `fastenough.js`

## Purpose

Run JavaScript. The module has two parts:

1. **`js.api`**: an engine-agnostic interface for creating realms, evaluating code, converting values, and exposing Python objects to scripts. Everything else in the project (notably `webapi`) talks to engines only through this interface.
2. **The pure Python engine**: the default implementation of `js.api`, with no dependencies outside the standard library, usable as an embeddable engine in other projects (the way SpiderMonkey or V8 are embedded).

Later, wrapper backends for SpiderMonkey and V8 implement the same interface, so the user can choose an engine at runtime. See [ADR 0005](../adr/0005-pluggable-js-engine-interface.md).

## Scope

In scope:

- ECMAScript language: lexer, parser (to an ESTree-like AST), and execution.
- Built-ins required by the spec (Object, Function, Array, String, Number, Boolean, Symbol, Error types, Math, JSON, Date, RegExp, Map/Set, Promise, iterators and generators, and so on), added incrementally.
- Job queue (microtasks) for promises, exposed so the host can drain it at the right time.
- Host integration: host functions, host objects with property hooks, value conversion between Python and JS.

Out of scope:

- Any web API (DOM, `fetch`, timers, `console`). These belong to `webapi`, which installs them into a realm.
- An event loop. The host (page driver) owns it and calls into the engine.

## Dependencies

- `js.api` and the pure Python engine: Python standard library and `fastenough.utils`.
- `fastenough.js.spidermonkey`, `fastenough.js.v8` (future): their binding packages, installed only through extras such as `fastenough[js-v8]`, and imported lazily so that `import fastenough.js` never requires them.

Must not import `dom`, `css`, `net`, `webapi`, `renderer` or `ui`.

## Public API sketch

Illustrative, not final.

```python
from fastenough import js

engine = js.get_engine("python")  # or "spidermonkey", "v8" when installed
js.available_engines()  # ["python", ...]

realm = engine.create_realm()
realm.evaluate("1 + 2")  # -> 3
realm.evaluate(source, filename="app.js")


def py_log(*args):
    print(*args)


realm.global_object.set("log", realm.host_function(py_log))
realm.evaluate('log("hello from js")')


class HostObjectSpec(Protocol):
    """Describes a Python-backed JS object (used by webapi for DOM wrappers)."""

    def get(self, realm, target, key): ...
    def set(self, realm, target, key, value): ...
    def has(self, realm, target, key): ...
    def own_keys(self, realm, target): ...


realm.run_jobs()  # drain the microtask queue
```

Value conversion rules (draft): JS `undefined`/`null` map to `js.Undefined`/`None`, numbers to `float` (and `int` when exact, configurable), strings to `str`, `BigInt` to `int`, `true`/`false` to `bool`. Objects stay as opaque `js.JSObject` handles that are valid only within their realm. Python callables become JS functions only when wrapped explicitly with `host_function`.

## Security rules

From [ADR 0021](../adr/0021-sandboxed-engine-process.md). They hold with and without the sandbox:

1. A script never holds a Python object, only values of the engine's own types. A host object exposes the properties its specification lists and never falls back to `getattr`, so nothing leads a script to `__class__` or `__globals__`.
2. Text from a page is never turned into Python source for `exec`, `eval` or `compile`. Compiling scripts to Python for speed needs its own ADR.

## Internal structure (planned)

```
fastenough/js/
  __init__.py         get_engine, available_engines, re-exports from api
  api.py              Engine, Realm, JSObject, HostObjectSpec, errors, value conversion
  python/             the pure Python engine
    lexer.py
    parser.py         ESTree-like AST
    compiler.py       (later) AST -> bytecode
    interpreter.py    AST walker first, bytecode VM later
    runtime/          object model, property descriptors, realms, environments
    builtins/         one file per built-in family
  spidermonkey/       (future) backend wrapper
  v8/                 (future) backend wrapper
```

## Standalone usage

```python
from fastenough import js

realm = js.get_engine().create_realm()
print(realm.evaluate("[1, 2, 3].map(x => x * 2).join(',')"))  # 2,4,6
```

## Current state

Empty directory.

## Roadmap

1. `js.api` drafted alongside the first engine work, kept small.
2. Lexer and parser for ES5 plus `let`/`const`, arrow functions, template literals, classes. Parser tests against the [test262-parser-tests](https://github.com/tc39/test262-parser-tests) suite.
3. Tree-walking interpreter with the core object model and enough built-ins to run simple page scripts.
4. Promises and the job queue, generators, async/await.
5. [Test262](https://github.com/tc39/test262) runner with an expected-failure list to track conformance.
6. Performance work: bytecode compiler and VM, inline caches for property access.
7. Native engine backends behind extras.

## Open questions

- Whether `RegExp` can reuse Python's `re` (syntax and semantics differ: lookbehind rules, Unicode sets, the `y` and `d` flags) or needs its own regex engine. A translation layer with fallbacks is a likely first step.
- Deep recursion: an AST walker on CPython hits the recursion limit on deeply nested code. An explicit-stack interpreter or early move to bytecode may be needed.
- Garbage collection: rely on Python's GC for JS objects (simplest), at the cost of finalization semantics (`WeakRef`, `FinalizationRegistry`).
- How much engine-specific behaviour (stack trace formats, error messages) `js.api` should normalize.
