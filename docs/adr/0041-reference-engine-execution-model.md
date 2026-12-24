# 0041. How the reference engine runs scripts

- Status: Accepted
- Date: 2026-12-24

## Context

`fastenough.js.python` is the reference implementation of `js.api` ([ADR 0040](0040-javascript-api-and-engines.md)). It is what other engines are compared with, what developers read to learn how a feature works, and what they change to try an idea. For it, being correct and easy to follow matter more than speed; a faster engine is a separate backend.

The choices below are hard to change once the built-ins are written against them.

How the interpreter is shaped. One loop of 200,000 iterations, `s = s + o.x * i`, written by hand in four shapes with the same JS-semantics helpers, on CPython 3.15:

| Shape | Time per iteration |
| --- | --- |
| Recursive AST walker | 1.8 µs |
| AST turned into nested Python closures | 1.2 µs |
| Bytecode VM written in Python | 2.4 µs |
| AST walker made of generators, driven by one loop with an explicit stack (the decision below) | 9.6 µs |
| The same, with literals and variable reads done inside the loop | 6.3 µs |
| Generated Python code | 0.37 µs |
| Plain Python, for comparison | 0.06 µs |

Generators, async functions and deep recursion. A JS generator suspends in the middle of evaluating an expression, so the interpreter's own state must be able to suspend. A recursive JS function nests interpreter calls. One recursive function (`f(n) = n === 0 ? 0 : 1 + f(n - 1)`), in three shapes, on CPython 3.11, 3.12, 3.13, 3.14 and 3.15:

| Shape | Can suspend | Deepest recursion under Python's default limit | With the limit raised to 1,000,000 |
| --- | --- | --- | --- |
| Recursive walker | no | 331, every version | 100,000 on 3.15 |
| Walker made of generators with `yield from`, as engine262 is in JS | yes | 331, every version | 100,000 on 3.15; the process crashes at 10,000 on 3.11 |
| Walker made of generators driven by one loop with an explicit stack | yes | 1,000,000 on every version (not bounded by the limit) | same |

These toys use three Python frames per JS call; a real interpreter uses many more, so a recursive shape under the default limit would stop after a few tens of JS calls. A library must not raise the process-wide recursion limit for its callers, and raising it crashes CPython 3.11.

## Decision

### An AST interpreter on one driver loop

The engine parses source to an AST and interprets it. There is no bytecode, no closure compilation and no generated Python ([ADR 0021](0021-sandboxed-engine-process.md), rule 2, holds without exception here).

This is the slowest of the shapes measured: four times the Python bytecode VM and five times a recursive walker. It is chosen anyway, because it is the only one that is spec-shaped, can suspend, and is limited in depth by nothing but memory, on every supported Python. A VM would be faster with the same explicit stack, but its code no longer reads like the specification's steps, and the reference engine is for reading and changing.

Each evaluation function is a Python generator that mirrors the specification's algorithm and asks the driver for what it needs:

```python
def evaluate_addition(node, context):
    left = yield Evaluate(node.left)
    left_value = yield GetValue(left)
    right = yield Evaluate(node.right)
    ...
```

The driver loop keeps the JS execution context stack and the interpreter's own stack as Python lists. So:

- Call depth within one run of the driver is limited only by the engine's limit, which raises a JS `RangeError`, never by Python's recursion limit and never by a crash, on every supported Python.
- A generator or `await` suspends by keeping its part of the stack; resuming puts it back. Generators, async functions, async generators and top-level `await` need no second interpreter.
- Every step passes through one place, where the step budget, the interrupt flag, progress reports ([ADR 0020](0020-progress-reports-and-cancellation.md)) and an optional trace hook for debuggers and teaching are checked.

**Anything that may run JS goes through the driver**, as a request it yields. That is more than evaluation: every internal method of an object (`get`, `set`, `has_property`, `delete`, `own_property_keys`, `define_own_property`, ...) can reach a getter, a setter or a proxy trap; `to_primitive`, `to_string` and `to_number` can call `valueOf` or `toString`; and built-ins that take callbacks (`Array.prototype.map`, `sort`, `String.prototype.replace`, promise reactions) call them. So these are all generators, and a built-in is written as a generator from the start. Only operations that can never run JS (on primitives, on property records, `same_value`) are plain functions.

A host function that calls back into JS (`dispatchEvent` inside a listener, a Python callback that calls a JS function) starts a nested run of the driver, which does use the Python stack. Such nesting is counted against a limit of its own, lower than the call depth, which ends in a `RangeError` (ADR 0040).

### Code that reads like the specification

- Modules follow ECMA-262's chapters: `runtime/` for the object model and abstract operations, `builtins/` one file per built-in family.
- Abstract operations keep their specification names in snake case (`ordinary_get`, `to_primitive`, `create_data_property_or_throw`), with the section id in the docstring so `tools/spec_section.py --page https://tc39.es/ecma262/ ID` prints it.
- Throwing is a Python exception carrying the JS value; `return`, `break` and `continue` are completion records, as in the specification.
- Ordinary and exotic objects are Python classes whose methods are the internal methods (`get`, `define_own_property`, `own_property_keys`, ...). Arrays, arguments objects, proxies, typed arrays, bound functions, string objects and module namespaces override them, as the specification's exotic objects do.
- A shortcut is allowed only where no script can tell it from the specification's steps, and it says so in a comment (for example a dense list behind an array).

### Values inside the engine

- **Strings** are Python `str` objects of UTF-16 code units: every character is at most U+FFFF, and a character beyond is stored as its surrogate pair. `length`, indexing and `charCodeAt` are then exact and O(1). The conversion to and from ordinary `str` happens at `js.api`.
- **Numbers** are always `float`, so `-0`, `NaN` and integer overflow behave as in JS. **BigInts** are Python `int` objects in their own wrapper type, so the two never mix by accident.
- **Property keys** are those strings and symbol objects. Own keys come out in the specification's order (integer indices ascending, then strings and symbols in creation order).

### Parsing

A hand-written recursive descent parser, with precedence climbing for expressions, produces ESTree-shaped nodes: `__slots__` classes with source positions, part of the public API so that tools (formatters, linters, minifiers) can use them. The parser does not run on the driver loop, so it limits nesting depth and raises a `SyntaxError` past that limit; the limit is measured to stay well inside Python's default recursion limit on 3.11. It is tested against test262-parser-tests.

### Regular expressions

An own backtracking engine, not Python's `re`. The syntax and semantics differ (lookbehind, `/u` and `/v` with Unicode sets, named groups, `/y`, `/d` indices), and `re` cannot be stopped while it backtracks, so one hostile pattern would freeze the tab past Stop. The regular expression engine counts its backtracking steps against the same step budget.

### Other parts

- **Memory.** Objects are Python objects, collected by Python. `WeakRef` and `FinalizationRegistry` use `weakref`; cleanup callbacks are queued through the host hook, never run from inside the collector. The memory budget is an estimate kept by the engine; the hard limit is the process limit of ADR 0021.
- **Time zones** come from `zoneinfo`. Where the system has no time zone database (Windows), `Date` uses UTC and the engine says so through the engine's capabilities.
- **`Intl`** needs CLDR data shipped as package data and rebuilt by a tool, like the public suffix list. Its scope (which locales, which services) is decided when it is started.
- **Conformance.** A test262 runner exists from the first built-in, with expected failures grouped by cause, as the html5lib and css-parsing harnesses keep theirs.

## Consequences

- **Depth does not stop large applications; speed does.** The JS call stack lives in the driver's own list, so JS recursion is limited by the engine's call depth (a setting, about 10,000 calls as in browsers, then a `RangeError`) and not by Python's. Three places still use the Python stack and each has its own limit: a host function that calls back into JS nests the driver once (real pages nest it a few levels, so a limit of a few dozen is enough); the parser nests per bracket and function (its limit is measured against large real bundles early, and expressions move to an explicit stack if bundles reach it); the regular expression engine backtracks on a stack of its own, never by recursion. What does stop large applications is speed. The measured driver loop was about 100 to 160 times slower than plain Python, and CPython is usually 30 to 100 times slower than V8 on such code, so the reference engine may be a few thousand to over ten thousand times slower than Chrome (an estimate, not a measurement): scripts that take a second in Chrome could take an hour. A JS object is a Python object with a dict, several times the size of a V8 object, so a large application's heap could reach gigabytes. The reference engine can be correct for an application such as Gmail and still not be usable for it; using one needs a native engine behind the same `js.api` (ADR 0040), and the browser should offer one as soon as one exists.
- The driver loop is the slowest of the measured shapes, in exchange for depth limited only by memory, suspension for free, and one place for limits and tracing. It behaves the same on every supported Python. Short cuts inside the loop that no script can see (literals and variable reads, measured above) are allowed and documented.
- Every built-in that can reach JS is a generator, which is less familiar to write than a plain function. The style guide in `docs/modules/js.md` shows the pattern.
- Debugging an evaluation step means reading a generator and the driver, not one recursive call. The trace hook and readable stack dumps of the driver's stack are part of the work.
- UTF-16 strings make the DOM boundary convert text both ways. That cost is paid at `js.api`, not by every string operation.
- Writing our own regular expression engine is a sizeable piece of work, and it is the price of Stop working.
- A faster pure Python engine (closures, generated Python) is not ruled out; it would be another backend with its own ADR, tested against this one.

## Alternatives considered

- **A recursive walker without generators.** Fast and readable, but generators and `await` would need a second interpreter or threads, and under Python's default recursion limit it stops after a few tens of JS calls.
- **`yield from` all the way down, as engine262 does in JS.** As readable as the decision, and faster, but bounded by the same recursion limit, and raising that limit crashes CPython 3.11.
- **Closure compilation.** About a third faster than a walker, but harder to read and to step through, and suspension is as hard as in a walker.
- **A bytecode VM.** Four times faster than the driver loop with the same explicit stack, but the compiler and the instruction set stand between the reader and the specification's steps.
- **Generated Python.** Five times faster than the walker, but it turns page text into Python code, which ADR 0021 forbids without an ADR of its own, and generated code is harder to follow.
- **Python's `re` with a translation layer.** Quick to start, but wrong in places and impossible to interrupt.
