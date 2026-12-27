# `fastenough.js`

## Purpose

Run JavaScript, in the browser and on its own. The module has three parts:

1. **`js.api`**: the engine-agnostic interface: engines, agents, realms, values, errors, interface templates for bindings, host hooks, binary data, limits. Everything else in the project (`webapi`, `js.node`) talks to engines only through it. See [ADR 0040](../adr/0040-javascript-api-and-engines.md).
2. **`js.python`**: the pure Python reference engine, with no dependencies outside the standard library. Correctness and readability come before speed: it is what other engines are tested against, and what developers read and change. See [ADR 0041](../adr/0041-reference-engine-execution-model.md).
3. **`js.node`**: a Node-compatible runtime, so that `python -m fastenough.js app.js` runs simple Node programs with `require`, `import`, `node_modules` and modules such as `fs`. See [ADR 0042](../adr/0042-node-compatible-runtime.md).

Other engines (one written in Rust, adapters around SpiderMonkey, V8 or QuickJS) are separate distributions that implement `js.api` and are found through the `fastenough.js_engines` entry point group ([ADR 0005](../adr/0005-pluggable-js-engine-interface.md), amended by ADR 0040).

## Scope

In scope:

- The ECMAScript language as current browsers implement it (roughly ES2024 and later): lexer, parser to ESTree-shaped nodes, interpreter, every built-in including `Proxy`, `Reflect`, `WeakRef`, `FinalizationRegistry`, typed arrays, `SharedArrayBuffer` and `Atomics`, modules, generators and async functions. `Intl` later.
- Everything a large web application such as Gmail needs from its engine, expressed in `js.api`: several realms per agent, bindings from WebIDL, exotic host objects (`WindowProxy`, cross-origin objects, `document.all`), every host hook, binary data without copies, structured serialization, limits and interrupts.
- The Node-compatible runtime and its command line (`js.node`).

Out of scope:

- Web APIs (DOM, `fetch` in pages, timers in pages): `webapi` installs them into a realm through `js.api`.
- The browser's event loop: the host drives the engine. `js.node` has Node's loop, for programs run on their own.

## Dependencies

- `js.api` and `js.python`: the standard library and `fastenough.utils`.
- `js.node`: also `fastenough.net` (for `fetch` and HTTP clients). Only `js/__main__.py` imports it, and the engine process of a tab never loads it.
- Native engines: their own bindings, in their own distributions.

Must not import `dom`, `css`, `webapi`, `renderer` or `ui`.

## Public API sketch

Illustrative, not final. `js.api` is provisional until an adapter for one native engine has been prototyped against it.

```python
from fastenough import js

js.available_engines()  # ["python", ...]
engine = js.get_engine("python")

agent = engine.create_agent(limits=js.Limits(steps=10_000_000, call_depth=10_000))
realm = agent.create_realm()
realm.evaluate_script("1 + 2")  # -> 3.0
realm.evaluate_script(source, url="https://example.com/app.js")


def log(*args):
    print(*args)


realm.global_object.set("log", realm.host_function(log))
realm.evaluate_script('log("hello from js")')
agent.perform_microtask_checkpoint()

# Bindings are data: one template per WebIDL interface, built by webapi.
template = js.InterfaceTemplate(
    "Element",
    parent=node_template,
    attributes=[js.Attribute("id", getter=get_id, setter=set_id)],
    operations=[js.Operation("getAttribute", get_attribute, length=1)],
)
wrapper = realm.wrap(element, template)  # the same JS object every time
```

Values: `undefined` is `js.Undefined` (and a Python `None` going in, so a host function that returns nothing returns `undefined`), `null` is `js.Null`, a Number is `float`, a BigInt `js.BigInt`, a string `str` (lone surrogates kept as surrogate code points); symbols and objects are handles valid only in their agent. JS exceptions arrive as `js.ThrownError` with structured stack frames; host functions throw with `js.ThrowError(value)` or `js.TypeError(...)` and the other native error types.

## Writing engine code

Anything that may run JS is a generator that yields its requests to the driver loop (ADR 0041): evaluation, every internal method of an object, the conversions (`to_primitive`, `to_string`, `to_number`) and every built-in that takes a callback. Plain functions are for what can never run JS.

```python
def array_prototype_map(this, args):
    o = yield ToObject(this)
    length = yield LengthOfArrayLike(o)
    callback = args.get(0)
    if not is_callable(callback):
        raise throw_type_error("callback is not a function")
    a = yield ArraySpeciesCreate(o, length)
    for k in range(length):
        key = to_string_index(k)
        if (yield HasProperty(o, key)):
            value = yield Get(o, key)
            mapped = yield Call(callback, args.get(1), [value, float(k), o])
            yield CreateDataPropertyOrThrow(a, key, mapped)
    return a
```

Names follow the specification's abstract operations, and each function's docstring names its section id, so `tools/spec_section.py --page https://tc39.es/ecma262/ ID` prints the steps it implements.

## Security rules

From [ADR 0021](../adr/0021-sandboxed-engine-process.md). They hold with and without the sandbox, for every engine:

1. A script never holds a Python object, only values of the engine's own types. A host object exposes the properties its specification lists and never falls back to `getattr`, so nothing leads a script to `__class__` or `__globals__`.
2. Text from a page is never turned into Python source for `exec`, `eval` or `compile`. The reference engine is an interpreter and never does (ADR 0041).

Page scripts run in the sandboxed engine process of their tab, beside the DOM; workers run in processes of their own. A library caller runs untrusted scripted pages through the `sandbox` client; running page scripts with `webapi` in the caller's own process needs an explicit argument saying the page is trusted (ADR 0040).

## Regular expressions

`fastenough.js.python.regexp` is ECMAScript 2025's regular expressions without Python's `re` ([ADR 0041](../adr/0041-reference-engine-execution-model.md)): the matching core only. The `RegExp` object, `lastIndex`, the result array of `exec` and `String.prototype.replace` belong to the built-ins.

### Interface

Sources and subjects are engine strings (UTF-16 code units), and every offset counts code units.

```python
from fastenough.js.python import regexp

regexp.validate_pattern(source, flags)  # None, or RegExpSyntaxError(message, offset)
pattern = regexp.compile_pattern(source, flags)  # flags from "dgimsuvy"
pattern.group_count, pattern.group_names  # ((name, (group numbers)), ...)
pattern.match(subject, index, budget=None)  # a Match starting at index, or None
pattern.exec(subject, last_index, budget=None)  # the first Match from last_index on
```

`Match` has `start`, `end` and `captures`, a tuple of `(start, end)` or `None` with the whole match first. `exec` is the search loop of RegExpBuiltinExec: it honours `y`, and reads nothing from `g` or `d`, which only concern the object. With `u` or `v`, an index inside a surrogate pair stands for the start of the pair, for `match` too. `validate_pattern` has the signature the parser expects for regular expression literals.

### Design

- `parser.py` follows the grammar of sec-patterns, with Annex B when neither `u` nor `v` is set, and raises every early error. It does not recurse on the Python stack: functions that would are generators run by `trampoline.run`. Groups and `v` classes may nest `MAX_NESTING_DEPTH` (256) deep.
- `charsets.py` is CompileToCharSet: sets of ranges, the set operations of `v`, case folding.
- `compiler.py` turns the tree into a flat list of instructions. The flags that modifiers change and the direction (backwards in a lookbehind) are fixed in each instruction.
- `matcher.py` runs the list with an explicit stack of backtracking entries. Captures, loop counters and iteration starts are registers, and each change pushes an undo entry. A lookaround marks the stack, and on success drops everything above the mark and keeps the captures. Its docstring lists the entries.

Shortcuts that no script can see: a repeated single character is one instruction with one backtracking entry, adjacent literal characters are compared at once, `exec` skips the positions where the first instruction cannot succeed, and a quantifier over something that only asserts runs at most once.

### The step budget

A step is one instruction executed, one backtracking entry popped or one character taken by a single-character repeat; text compared or skipped all at once costs a sixteenth of a step per character. A backreference under `i` and the characters read for a class with strings cost a step each, charged after the instruction has run. `budget.charge(steps)` is called at least every 1024 steps and once when a call ends. What it raises passes through, and the pattern holds no state between calls, so it stays usable.

### Unicode data

`tools/update_js_unicode.py` writes three gzip files (about 45 KB) to `regexp/data/` from the Unicode 17.0.0 files of unicode.org: General_Category, Script, Script_Extensions and the binary properties, the properties of strings, simple case folding, and the one-code-unit uppercase mapping of Canonicalize without `u`. Its docstring gives the formats. They are loaded on first use. `ID_Start` and `ID_Continue` are among the binary properties (`unicode_data.binary_property`). Running the tool again gives the same bytes. After a new Unicode version, change `VERSION` in it.

### Tests

`tests/js/python/regexp/data/` holds what Node's `RegExp` does with tables of patterns, written by `node tools/js_regexp_oracle.mjs`; the tests need no Node. Where V8 differs from the specification the test lists the pattern and the reason. `tools/bench_js_regexp.py` times typical patterns.

### Known gaps

- Speed: a few million steps a second. A pattern that starts with a repeated class (an email address) is retried at every position, giving characters back one at a time.
- Memory: the backtracking stack has no limit of its own and grows with the subject (about 300 MB for `(a|b)*c` over a million characters). The step budget bounds it indirectly.
- A required repetition that matches nothing is repeated as written: `(?:a|){9007199254740991}` runs until the budget stops it, where V8 returns at once.
- Where the text of the specification and browsers differ: `\p{Lu}` is case folded under `vi` like `\p{gc=Lu}`, as V8 does; `\p{sc=Hrkt}` is an empty set, which V8 rejects.
- Quantifier bounds above 2^53 are all 2^53; which of two bounds is larger is still decided exactly.

## Internal structure (planned)

```
fastenough/js/
  __init__.py         get_engine, available_engines, re-exports from api
  __main__.py         python -m fastenough.js (imports js.node lazily)
  api/                Engine, Agent, Realm, values, errors, templates, hooks, limits
  python/             the reference engine
    parser/           lexer, parser, ESTree-shaped nodes
    interpreter/      the driver loop and evaluation generators
    runtime/          object model, abstract operations, environments, realms
    builtins/         one file per built-in family
    regexp/           the regular expression engine
  node/               the Node-compatible runtime
    cli.py            command line and REPL
    loop.py           Node's event loop
    modules/          CommonJS and ES module loading, resolution
    builtins/         path, fs, process, events, util, buffer, ...
```

## Standalone usage

```sh
python -m fastenough.js app.js arg1 arg2
python -m fastenough.js -e "console.log([1, 2, 3].map(x => x * 2).join(','))"   # 2,4,6
python -m fastenough.js                                                          # REPL
```

```python
from fastenough import js

realm = js.get_engine().create_agent().create_realm()
print(realm.evaluate_script("[1, 2, 3].map(x => x * 2).join(',')"))  # 2,4,6
```

## Current state

Not started. The package directory does not exist yet.

## Roadmap

1. ADRs 0040, 0041 and 0042 (accepted).
2. Lexer and parser with ESTree-shaped nodes, tested against test262-parser-tests.
3. The driver loop, object model and core built-ins, a first `js.api`, `python -m fastenough.js -e`, and the test262 runner with grouped expected failures.
4. Generators, async functions, promises and the microtask queue, ES modules, the regular expression engine.
5. `js.node`, first set of modules, and the first milestone: `semver`, `minimist` and `marked` give the same output as Node.
6. The API suite (`tests/js/api/`) complete, and an adapter for one native engine prototyped against `js.api` before it is called stable.
7. `webapi`: the WebIDL parser, templates, the HTML event loop and page scripts in the sandboxed engine process. This needs `sandbox` (ADR 0021) and style and layout invalidation after DOM mutations in `css` and `renderer`.
8. Workers, `SharedArrayBuffer`, `Intl`, the remaining Node modules.

## Open questions

- How many Python frames the parser uses per nesting level, and so its nesting limit (ADR 0041).
- Which `Intl` locales and services to ship, and how big the CLDR data may be.
- Whether the web-standard globals Node shares with browsers (`URL`, `TextEncoder`, `console`, `EventTarget`) move into a DOM-free part of `webapi` (ADR 0042).
- The Node version whose behaviour `js.node` follows, and the list of differences from it.
