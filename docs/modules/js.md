# `fastenough.js`

See also the [implementation notes](js-notes.md) of each finished step.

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

`js.api` is provisional until an adapter for one native engine has been prototyped against it. `realm.evaluate_script(source, url=...)` runs a script and gives its completion value; `compile_module`, interface templates and `realm.wrap` are not there yet.

```python
from fastenough import js

js.available_engines()  # ["python", ...]
engine = js.get_engine("python")

agent = engine.create_agent(limits=js.Limits(steps=10_000_000, call_depth=10_000))
realm = agent.create_realm()


def double(value, index, array):
    return value * 2


array = realm.global_object.get("Array")
numbers = array.get("of").call(None, 1, 2, 3)
map_ = array.get("prototype").get("map")
doubled = map_.call(numbers, realm.host_function(double))
array.get("prototype").get("join").call(doubled, ",")  # -> "2,4,6"

agent.enqueue_microtask(lambda: print("later"))
agent.perform_microtask_checkpoint()

promise, resolve, reject = realm.create_promise()
resolve("done")
agent.perform_microtask_checkpoint()
realm.promise_state(promise), realm.promise_result(promise)  # -> ("fulfilled", "done")
```

```python
realm.evaluate_script("var a = 1; a + 2")  # -> 3.0
try:
    realm.evaluate_script("function f() { null.x } f()", url="a.js")
except js.ThrownError as error:
    print(error.name, error.message, error.frames[0])
```

A syntax error is a `ThrownError` named `SyntaxError` with one frame at its place. The frames of an uncaught exception list each active JS call, innermost first, with the function's name, the script's url, and the line and column (from 1, in UTF-16 code units). `webapi` will declare each WebIDL interface as data:

```python
# Not implemented yet.
template = js.InterfaceTemplate(
    "Element",
    parent=node_template,
    attributes=[js.Attribute("id", getter=get_id, setter=set_id)],
    operations=[js.Operation("getAttribute", get_attribute, length=1)],
)
wrapper = realm.wrap(element, template)  # the same JS object every time
```

Values: `undefined` is `js.Undefined` (and a Python `None` going in, so a host function that returns nothing returns `undefined`), `null` is `js.Null`, a Number is `float`, a BigInt `js.BigInt`, a string `str` (lone surrogates kept as surrogate code points); symbols and objects are handles valid only in their agent. JS exceptions arrive as `js.ThrownError` with structured stack frames; host functions throw with `js.ThrowError(value)` or `js.TypeError(...)` and the other native error types, and a `js.ThrownError` they let through is thrown on as the value it was. A script that runs past its step budget, or is interrupted, raises `js.Terminated`.

## Writing engine code

Evaluating a node is described under "Evaluation". Anything that may run JS is a generator that the driver loop runs (ADR 0041): evaluation, every internal method of an object, the conversions (`to_primitive`, `to_string`, `to_number`) and every built-in that takes a callback. Plain functions are for what can never run JS. The contract in full is the docstring of `js/python/interpreter/driver.py`:

- **A yield is a call.** `value = yield get(o, key)` runs the generator that `get` returns and gives its return value, or throws its exception here. Yield only generators (and the two requests under "Suspending" below), and never call with `yield from`, which nests on the Python stack. An operation that is one internal method call is a plain function returning that generator (`get` returns `o.get(key, o)`).
- **Throwing** is the exception `JSThrow`. A JS `catch` or `finally` is `except JSThrow` that records the completion, followed by ordinary code; never a Python `finally`, and never catch `BaseException`. Python `finally` is only for bookkeeping that must run on termination too.
- **A step** is one resumption of a generator. The budget, `interrupt()`, progress reports and the trace hook are checked there, so every loop that can run long must yield or call `agent.charge` in each turn. A step is a unit of the engine, not of the script: how many steps a script takes changes when the engine does.
- **Suspending.** `sent = yield Suspend(value)` suspends a slice of the stack, which `run_slice` runs again (see "Generators"). Inside an async body or generator, `value = yield await_value(v)` is the specification's `Await(v)`: a `Suspend` of the subclass `Await`, so whoever runs the slice can tell it from a `yield`. It is only valid inside a slice. A frame that can be inside a slice must never change agent state (contexts, call depth, the microtask queue) in a Python `finally`: a dropped slice is closed by the garbage collector in the middle of whatever else is running.
- **`return` can arrive inside an expression.** `generator.return()` raises `GeneratorReturn` at the `yield`. Code that cleans up in `except JSThrow` around something that can `yield` (closing an iterator, say) must handle it too.
- **Current realm.** Operations take no realm; `raise throw_type_error("...")` and `to_object` use that of the running execution context.

A built-in is called as `behaviour(this, args, new_target)` with `args` a list (`arg(args, i)` is `undefined` when missing):

```python
def array_map(this, args, new_target):
    obj = to_object(this)
    length = yield length_of_array_like(obj)
    callback = arg(args, 0)
    if not is_callable(callback):
        raise throw_type_error("Callback is not a function")
    result = yield array_species_create(obj, length)
    for k in range(length):
        key = str(k)
        if (yield has_property(obj, key)):
            value = yield get(obj, key)
            mapped = yield call(callback, arg(args, 1), [value, float(k), obj])
            yield create_data_property_or_throw(result, key, mapped)
    return result
```

Names follow the specification's abstract operations, and each function's docstring names its section id, so `tools/spec_section.py --page https://tc39.es/ecma262/ ID` prints the steps it implements. A property key is a Python `str` of UTF-16 code units or a `Symbol`, and a property name is never looked up as a Python attribute.

## Evaluation

`js.python.interpreter` walks the parser's AST on the driver loop. Its files:

| File | What it holds |
| --- | --- |
| `core.py` | the dispatch table `EVAL`, completions, `ScriptRecord`, stack frames |
| `expressions.py`, `operators.py`, `references.py` | expressions, the operators, identifier and property references |
| `quick.py` | work that runs no JS, done without a generator |
| `statements.py`, `patterns.py`, `iteration.py` | statements, destructuring, `for-in`, `for-of`, spread, templates |
| `functions.py`, `classes.py` | function objects and their instantiation, classes and `super` |
| `script.py` | `ScriptEvaluation` and `GlobalDeclarationInstantiation` |
| `static.py` | the static semantics |

Environment records, private names and the arguments objects are in `js.python.runtime`; `eval` is in `builtins/global_eval.py` and `Function()` in `builtins/function.py`.

**Calling convention.** `evaluate(node, cx)` is `EVAL[type(node)](node, cx)` and returns either a value or a generator, told apart by `type(result) is GeneratorType`. A node that evaluates another node is a generator, or does it all with `quick`, which never recurses (see "Short paths"), so the depth of an expression never becomes Python recursion.

**Completions.** A normal completion is the value itself, `None` standing for *empty*. `break`, `continue` and `return` are an immutable `Abrupt(kind, value, target)` returned by statements. Only `throw` is an exception (`JSThrow`), and an engine exception never stands for a JS completion.

**What is inlined, and why.** Work that can run no JS is done at once, without a generator, when no script can tell: see "Short paths". Anything that can reach a getter, a setter, a proxy or a conversion of an object yields. Every turn of a loop yields or calls `agent.charge`, so the step budget and `interrupt()` stop any loop.

**Static semantics** (declared names, Annex B candidates, whether a function needs `arguments`, whether a loop body can capture its environment) are computed once and cached on the node (`Node.info`). The tree is otherwise never written: the same tree runs in many realms (`engine.py` keeps a bounded cache of parsed scripts), and per-realm state such as template objects is in the `ScriptRecord`.

**Not implemented yet.** Proper tail calls, as in V8.

**test262** (commit `3bdf15a6`, scenarios, after round 3's second wave; a timeout counts as a failure). Nothing is unsupported, and every failure has a cause in `tests/js/conformance/test262_expected_failures.txt`: 12 tests need more than 20 million steps in loops of their own (six `copyWithin` scenarios, four of `decodeURI` and `decodeURIComponent`, two of one `\S+` test), 34 need proper tail calls and 23 V8's `.caller` on sloppy functions. Skipped are features after ES2025, `SharedArrayBuffer`, `Atomics` and the host features `$262` lacks. The first wave passed 62,210, round 2 53,814. The `built-ins` and `all` rows include the 894 scenarios that pass since the runner does `buildString` itself (see "test262", 2026-12-30).

| Directory under `test/` | pass | fail | unsupported | skip |
| --- | --- | --- | --- | --- |
| `annexB` | 1229 | 0 | 0 | 124 |
| `built-ins` | 35050 | 33 | 0 | 12620 |
| `language/arguments-object` | 458 | 2 | 0 | 0 |
| `language/asi` | 204 | 0 | 0 | 0 |
| `language/block-scope` | 287 | 0 | 0 | 0 |
| `language/comments` | 81 | 0 | 0 | 0 |
| `language/computed-property-names` | 96 | 0 | 0 | 0 |
| `language/destructuring` | 37 | 0 | 0 | 0 |
| `language/directive-prologue` | 62 | 0 | 0 | 0 |
| `language/eval-code` | 454 | 0 | 0 | 0 |
| `language/export` | 3 | 0 | 0 | 0 |
| `language/expressions` | 20789 | 16 | 0 | 758 |
| `language/function-code` | 281 | 0 | 0 | 0 |
| `language/future-reserved-words` | 85 | 0 | 0 | 0 |
| `language/global-code` | 75 | 0 | 0 | 0 |
| `language/identifier-resolution` | 22 | 0 | 0 | 0 |
| `language/identifiers` | 535 | 0 | 0 | 0 |
| `language/import` | 16 | 0 | 0 | 119 |
| `language/keywords` | 50 | 0 | 0 | 0 |
| `language/line-terminators` | 82 | 0 | 0 | 0 |
| `language/literals` | 1041 | 0 | 0 | 0 |
| `language/module-code` | 599 | 0 | 0 | 5 |
| `language/punctuators` | 22 | 0 | 0 | 0 |
| `language/reserved-words` | 53 | 0 | 0 | 0 |
| `language/rest-parameters` | 42 | 0 | 0 | 0 |
| `language/source-text` | 2 | 0 | 0 | 0 |
| `language/statementList` | 160 | 0 | 0 | 0 |
| `language/statements` | 17815 | 18 | 0 | 401 |
| `language/types` | 211 | 0 | 0 | 0 |
| `language/white-space` | 134 | 0 | 0 | 0 |
| `all` | 79975 | 69 | 0 | 14027 |

## Short paths

A generator costs far more than a function call: it is made, resumed, and ends by raising `StopIteration` through the driver. So the usual case of an operation is done at once where it can run no JS. ADR 0041 stands: the tree is still walked, and the full path of every operation is still there, beside the short one.

| Short path | Where | Taken when | Full path otherwise |
| --- | --- | --- | --- |
| Loads: literals, `this`, identifiers, member chains | `quick.load`, `references.identifier` | names are in declarative records or are own data properties of the global object; properties are data properties (or absent) on ordinary objects | `with`, accessors, proxies, namespaces, mapped `arguments`, `super`, private names |
| Operators over loads: binary, `!`, `typeof`, `-`, then `&&`, `||`, `??` | `quick.operand`, `quick.condition` | the operator needs no conversion of an object | the operator's generator |
| `=`, `+=` and the like, `++`, `--` | `quick.assign`, `quick.update` | a binding of a declarative record, or a write `set_now` can do | `reference_of` and `PutValue` |
| `[[Get]]` | `objects.get_now` | every object on the way is ordinary for `[[Get]]` | `JSObject.get` |
| `[[Get]]` of a typed array | `TypedArrayObject.get_exotic_now` | an element, a data property, or `length`, `byteLength`, `byteOffset` and `buffer` through the engine's own getters (`own_getters`) | `TypedArrayObject.get`, for other getters, other numeric strings and exotic prototypes |
| `[[Set]]` | `objects.set_now` | a writable own data property, or a new one with no setter, read-only property or exotic object on the chain; array elements | `JSObject.set` |
| `instanceof` | `operations.instanceof_now` | the default `Symbol.hasInstance`, a data `prototype`, ordinary prototypes | `instanceof_operator` |
| Calls | `expressions._call` | the callee and arguments are loads, or need their own generator one by one; a built-in that runs no JS takes none | `evaluate_callee` for `super`, `with`, optional and computed shapes |
| `if`, `?:`, `let`, `const`, `var`, object literals, `return` | `statements.py`, `expressions.py` | their expressions are as above | a generator from the point that needs it |

A function body's `return` runs in its caller's generator. The statements of a block under `if` without declarations run with no generator until one needs it (`statements._block_from` does the rest); an `else if` is a turn of the same loop, and at most four `if` in blocks of each other nest on the Python stack. A call with plain parameters, defaults or a rest parameter binds them without one, and a sloppy function without `let`, `const` or `class` gets no second environment.

**The rule for adding one.**

1. It does exactly what the specification's steps would, or it gives up having changed nothing a script can see, and the full path starts from the beginning. So a short path only reads until it is sure, and its one write comes last.
2. It raises nothing the full path would not raise, and `cx.node` is what the full path would have left (error positions and `stack` come from it).
3. It never recurses with the shape of the program: `quick.py` puts one operator over loads and `&&`, `||` over operands, and a member or logical chain longer than `MAX_CHAIN` (8) misses at once, or each node of it would walk the rest again. A plain evaluator never calls `evaluate` on a node that could evaluate another plain evaluator's children.
4. An exotic object is left to its own methods (`get_exotic_now` is one, and gives `None` unless its class says otherwise). The flags `plain_get`, `plain_chain` and `plain_set` are worked out from a class's methods when it is defined, so a new exotic class is left alone without being listed.
5. A loop still reaches the driver or `agent.charge` in every turn.
6. A test in `tests/js/python/interpreter/test_short_paths.py` shows it cannot be told apart, and a measurement shows it is worth its lines.

**Figures.** CPython 3.15.2, quiet machine, before (master 571f585) and after.

| `tools/bench_js_node.py` | before | after | Node 26.15.0 |
| --- | --- | --- | --- |
| `pipeline` of 2,000 chunks of 1 KiB | 5.53 s | 2.90 s | 0.005 s |
| `net` echo, 16 MiB | 2.08 s | 1.35 s | 0.037 s |
| 200 short connections | 4.87 s | 2.70 s | 0.058 s |

| `tools/bench_js_eval.py`, us per iteration | before | after |
| --- | --- | --- |
| driver loop (globals) | 23.7 | 10.9 |
| driver loop (locals) | 9.0 | 6.4 |
| arithmetic (locals, `let`) | 4.5 | 3.5 |
| function call | 14.7 | 11.0 |
| method call, two arguments | 17.4 | 12.6 |
| property writes | 38.7 | 11.4 |
| `if` and `&&` on properties | 20.5 | 9.8 |
| object literal | 15.4 | 8.0 |
| closure, made and called | 32.2 | 31.5 |
| generator, per value | 34.0 | 32.6 |
| typed array, per element | 46.2 | 46.6 |
| `await`, per await | 39.6 | 39.7 |

Since then (2026-12-30, master f3a2abb before; the stream code calls fewer functions for each chunk and checks it once, and `if` blocks and typed array reads take no generator):

| | before | after |
| --- | --- | --- |
| `pipeline` of 2,000 chunks of 1 KiB | 2.80 s | 1.83 s |
| `net` echo, 16 MiB | 1.23 s | 1.05 s |
| 200 short connections | 2.59 s | 2.44 s |
| typed array, per element | 44.0 us | 26.1 us |
| `if` and `&&` on properties | 9.2 us | 8.1 us |

Calls, closures, object literals, generators and `await` cost what they did.

The `pipeline` program takes a fifth of the driver steps it took (5.4 million to 1.0 million). What is left is mostly JS calls, two generators each (the call expression and `[[Call]]`), and the blocks, tests and declarations that hold a call.

## Generators

`interpreter/generators.py` has the generator object, `next`/`throw`/`return` and the evaluators of `yield` and `yield*`; `builtins/generator.py` has `%GeneratorFunction%` and `%GeneratorPrototype%`.

**Suspension.** A generator's body runs as a *slice* of the driver's stack. `run_slice(frames, value, error)` (in `driver.py`) yields a `Resume` request, which puts the frames on the stack and sends or throws into the top one. A `yield` evaluator yields `Suspend(result_object)`; the driver finds the nearest `run_slice` frame below, moves everything above it into `Suspend.frames`, and `run_slice` returns the `Suspend`. The frames are ordinary Python generators kept on the generator object, so any later run of the agent can resume them: a nested one from a host function, a microtask checkpoint, or `next` called from Python. Both requests are handled only when what was yielded is not a generator, so plain calls cost what they did.

**Execution contexts.** A generator function's call instantiates the parameters, makes the object and keeps the call's execution context on it. `next` pushes that context again (with the call-depth check) and pops it when the slice suspends or finishes, from a frame below the slice. Nothing in a suspended slice holds agent state. A `RangeError` from the depth check leaves the generator suspended.

**Abandoned generators.** A suspended generator that nothing refers to is collected at any moment, and Python closes its frames, running their Python `finally` blocks. Those only restore the environments of the generator's own context (the rule under "Writing engine code"), and JS `finally` blocks never run. A collected `yield*` chain is closed one generator after another (`GeneratorObject.__del__` queues the slices), since closing each inside the one before would overflow Python's stack.

**`return(v)` and `throw(e)`.** `throw` throws `JSThrow` into the frame that yielded. `return` throws `GeneratorReturn`, which is not a `JSThrow`: JS `catch` does not see it, and it passes up through the expression evaluators. The `try` statement and `for-of` turn it into the `return` completion it stands for, so that a `finally` can override it (by returning, throwing, `break`, `continue`, or by yielding, after which `return()` gives `{done: false}`) and iterators are closed with a normal completion (an error of the iterator's `return` replaces the generator's). Array patterns close their iterator the same way; `yield*` passes it to the inner iterator. The body's bottom frame turns it into the return value.

**`await` uses the same slices and requests**; see "Async functions and async generators".

**Limits.** Each level of a `yield*` chain uses two entries of `Limits.call_depth` (the built-in `next` and the generator), so under the default of 10,000 a chain of about 5,000 gives a `RangeError`, about where V8's stack ends too. Each `next` on such a chain runs down the whole chain.

**test262** (commit `3bdf15a6`, scenarios). Everything that fails or is unsupported in the directories of generators needs async functions, promises, typed arrays, `ArrayBuffer` or `DataView`.

| Directory under `test/` | pass | fail | unsupported | skip |
| --- | --- | --- | --- | --- |
| `language/statements/generators` | 518 | 0 | 0 | 0 |
| `language/expressions/generators` | 554 | 0 | 0 | 0 |
| `language/expressions/yield` | 123 | 0 | 0 | 0 |
| `built-ins/GeneratorPrototype` | 122 | 0 | 0 | 0 |
| `built-ins/GeneratorFunction` | 44 | 0 | 2 | 0 |
| `language/statements/for-of` | 1380 | 46 | 0 | 18 |
| `language/expressions/object/method-definition` | 391 | 4 | 194 | 0 |
| `language/statements/class` | 6431 | 62 | 2302 | 35 |
| `language/expressions/class` | 5831 | 44 | 2290 | 26 |

All of `test/language` with generators: 32,552 pass, 226 fail, 10,266 unsupported, 1,971 skipped, with no failure that the expected failures of round 2 did not already list, and 6,153 of those entries now passing. Unsupported are async functions (9,819) and modules (447). The failures are `Promise`, typed arrays, `ArrayBuffer`, `DataView`, proper tail calls and V8's `.caller`.

In the other directories of `test/language` nothing changed since round 2; in these, with fail counts as before:

| Directory under `test/language` | pass | unsupported |
| --- | --- | --- |
| `arguments-object` | 228 → 338 | 230 → 120 |
| `computed-property-names` | 86 → 96 | 10 → 0 |
| `eval-code` | 306 → 354 | 144 → 96 |
| `expressions` | 12644 → 15786 | 8011 → 4869 |
| `rest-parameters` | 34 → 36 | 8 → 6 |
| `statements` | 9685 → 12526 | 8010 → 5169 |

## Async functions and async generators

`interpreter/async_functions.py` has `await` and `AsyncBlockStart`, `interpreter/async_generators.py` the async generator object, `yield` in it and async iteration; `builtins/async_function.py` and `builtins/async_generator.py` the built-ins.

**`await`.** `await_value(v)` does `PromiseResolve(%Promise%, v)` in the body (so a throwing `constructor` getter is the body's throw) and yields `Await(promise)`. The specification's `PerformPromiseThen` is done by whoever ran the slice (`await_reactions`), since the slice's frames are only known there; no script can tell. The two reactions are internal built-ins without an execution context of their own, so a resumption costs no entry of the call depth. They are called through `call_job_callback` like any handler, so an embedder's job hook sees them.

**Lifetime.** The reactions on the awaited promise are all that keeps a waiting body alive. When nothing refers to that promise any more, the body is collected, its frames are closed, and no JS `finally` runs. A chain of async functions awaiting one another is closed one after another (`generators.close_dropped`), not one inside another.

**`async_block_start`.** It pushes the body's context for each run of the slice, the first and each resumption, with the call-depth check, pops it from below the slice, and settles the capability once. A run that finds the call stack full ends the body: the capability is rejected with the `RangeError` and no JS of the body runs. A module with top-level `await` can call it with a capability and a context of its own. An async function's promise is made before its parameters are instantiated, so an error there rejects it.

**Errors that are not JS.** Only `JSThrow` becomes a rejection. `Terminated` (a `BaseException`) and `NotImplementedError` pass through to the host's call that started the run, the first call or the checkpoint that resumed the body, and the promise stays pending. With a `call_job_callback` hook the resumption is a nested run through host code, so `ObjectHandle`'s calls mark `NotImplementedError` as the engine's, which a host function then lets pass. A terminated async generator is completed; one that was waiting on an `await` whose job was discarded stays executing and its requests never settle.

**Async generators.** `AsyncGeneratorObject` is not a `GeneratorObject`, so neither family's methods accept the other. Its states are suspended-start, suspended-yield, executing (also while the body waits on an `await`), draining-queue and completed. `next`, `return` and `throw` make a promise, add a request to the queue and, when the generator is suspended, run it. The runner tells the two ways a slice stops apart: an `Await` registers reactions that run it again; a plain `Suspend` is a `yield`, which completes the first request (the generator still executing, so that a `then` getter that calls `next` only queues) and then either continues at once with the next request or suspends. The waiting for a `return` value on a generator that has not started or has completed (`AsyncGeneratorAwaitReturn`) uses reactions too, and draining the queue is a loop.

`yield v` awaits `v`; `return v` awaits at the statement, so that an enclosing `try` sees a rejection; `return()` at a `yield` raises `GeneratorReturn` there, where its value is awaited. `yield*` awaits each inner result and passes its value on without awaiting it again.

**The call stack.** `next` on a generator that was suspended, with no room for its context, rejects that request with a `RangeError` and leaves it suspended, as a generator does. After an `await` there is nothing to stay suspended at, and the generator ends.

**Async iteration.** `get_async_iterator` makes a synchronous iterator async through an Async-from-Sync Iterator (`%AsyncFromSyncIteratorPrototype%`, which scripts never see), which closes the synchronous iterator when a value rejects. `for await` branches once before the loop, so `for-of` does no more work per value than before.

**Limits.** A delegation chain uses the call depth as a chain of generators does. A recursion of async functions uses one entry for each level that has not reached its first `await`.

**test262** (commit `3bdf15a6`, scenarios). No scenario in these directories fails or is unsupported.

| Directory under `test/` | pass | fail | unsupported | skip |
| --- | --- | --- | --- | --- |
| `language/statements/async-function` | 141 | 0 | 0 | 0 |
| `language/expressions/async-function` | 177 | 0 | 0 | 0 |
| `language/expressions/async-arrow-function` | 118 | 0 | 0 | 0 |
| `language/expressions/await` | 44 | 0 | 0 | 0 |
| `language/statements/async-generator` | 598 | 0 | 0 | 0 |
| `language/expressions/async-generator` | 1228 | 0 | 0 | 0 |
| `language/statements/for-await-of` | 2427 | 0 | 0 | 4 |
| `built-ins/AsyncFunction` | 36 | 0 | 0 | 0 |
| `built-ins/AsyncGeneratorFunction` | 46 | 0 | 0 | 0 |
| `built-ins/AsyncGeneratorPrototype` | 96 | 0 | 0 | 0 |
| `built-ins/AsyncIteratorPrototype` | 8 | 0 | 0 | 18 |
| `built-ins/AsyncFromSyncIteratorPrototype` | 76 | 0 | 0 | 0 |

All of `test/language`: 42,537 pass, 154 fail (typed arrays 118, proper tail calls 34, V8's `.caller` 2), 1,041 unsupported (`import()` 795, top-level `await` 246), 1,283 skipped, with no failure that was not already expected. `test/annexB` and `test/built-ins` without `RegExp/property-escapes` and `RegExp/CharacterClassEscapes` (slow, and untouched by this step): 29,217 pass, 5,277 fail (typed arrays 5,250, V8's `.caller` 21, step budget 6), none unsupported.

## The parser

`fastenough.js.python.parser` is a hand-written lexer and recursive descent parser (precedence climbing for the binary operators) for ECMAScript 2025 and Annex B's syntax for web browsers. It is part of the reference engine and works without it.

```python
from fastenough.js.api.strings import to_code_units
from fastenough.js.python.parser import JSSyntaxError, parse_module, parse_script

program = parse_script(to_code_units("let a = 1"), strict=False)
program.body[0].kind  # "let"
program.to_dict()  # the ESTree JSON form
```

- **Input** is an engine string (UTF-16 code units); offsets and columns count code units.
- **Nodes** (`parser.nodes`) follow ESTree: `__slots__` classes with `type`, `start`, `end` and `loc` (lines from 1, columns from 0). Parentheses leave no node; `node.to_dict(positions=False)` drops the positions. A string literal's value is an engine string, a number a `float`, a BigInt an `int` with its digits in `bigint`, a regular expression `None` with `regex`. `TemplateElement.value["cooked"]` is `None` for an invalid escape in a tagged template.
- **Errors** are `JSSyntaxError(message, offset, line, column)`.
- **Code made at run time:** `parser.parser.parse_eval` takes what a direct `eval`'s caller allows (strictness, `new.target`, `super`, `arguments`, private names), and `parse_dynamic_function` parses the parts of `Function()` each by itself and then together.
- **Regular expressions:** the parser checks the flags; `validate_regexp(pattern, flags)` checks the pattern, by default the regexp engine's `validate_pattern` (`None` checks the flags only).
- **Depth:** the parser recurses, so `MAX_NESTING_DEPTH` (100) limits nested expressions, statements, patterns, parameter defaults, computed keys, classes and `new`. A level costs at most 7 Python frames on CPython 3.11, leaving room under the default recursion limit; `sys.setrecursionlimit` is never called. Long chains (`a=b=c`, `x?y:...`, `else if`, operators, labels) are loops. The deepest file in npm's sources reaches 24.
- **Early errors** are reported while parsing (`parser.py`, with scope and context state in `scopes.py`): strict mode (`with`, legacy octal, `delete identifier`, `eval` and `arguments`, reserved words, duplicate parameters), redeclarations with Annex B.3's exceptions, labels, `break`, `continue`, `return`, `new.target`, `super`, class members and private names, `yield` and `await` in parameters, `arguments` in field initializers and static blocks, module export names, and invalid assignment targets and patterns.
- **Testing:** `tests/js/python/parser/`, test262-parser-tests in `tests/data/test262-parser-tests/`, and `tools/js_test262_parse.py` over a test262 checkout. `tools/bench_js_parse.py` times it: about 0.3 s per MB to lex and 1 s per MB to parse on npm's sources.
- **Identifiers** come from the regular expression engine's Unicode 17.0.0 tables (`ID_Start`, `ID_Continue`), the same on every Python.
- **Known gaps:** `accessor`, decorators and other proposals after ES2025 are not parsed.

## Built-ins

`fastenough.js.python.builtins` has one module per family, each installed into a new realm by its `install(realm)`. Besides what round 1 had, it holds `Boolean`, `Number`, `BigInt`, `Math` (with `f16round`), the URI functions with Annex B's `escape` and `unescape`, `String` (every method except `match`, `matchAll`, `replace`, `replaceAll`, `search` and `split`, which come with `RegExp`), the rest of `Object` and `Array`, `JSON` and `Date`. Each function follows its section of ECMA-262 step by step; one that can run JS is a generator. Names, lengths and attributes are tested against Node's (`tests/js/python/builtins/data/properties.json`).

Loops a script controls reach the driver each turn, through an internal method call or `Agent.charge` (string work, URI coding, JSON), so the step budget and `interrupt()` stop them. Strings are checked against `MAX_STRING_LENGTH` before they are built.

Choices where the specification leaves them open:

- **Numbers:** `toFixed`, `toExponential` and `toPrecision` use integer arithmetic on the exact value of the double. `toString` with another radix is V8's algorithm. `Math`'s transcendental functions give what Python's `math` gives; `Math.random` is a `random.Random` per realm, seeded from `os.urandom`.
- **Strings:** case conversion is `str.lower` and `str.upper` on code points (Unicode's full default mapping), `normalize` is `unicodedata`'s. `localeCompare` compares the code points of the NFD forms, so canonically equivalent strings are equal. Without `Intl`, the `toLocale...` methods of every type give what the plain ones do.
- **`join` and `toLocaleString` of an array already being joined** give `""`, as V8 does, where the specification would recurse until the stack is full.
- **Sorting** is a stable bottom-up merge sort that calls the comparator through the driver, so an inconsistent comparator still ends. Without a comparator and with primitives only, Python sorts their strings.
- **Deep data:** nothing recurses on the Python stack. `flat` gives a `RangeError` when its stack is as deep as `Limits.call_depth` (an array holding itself), and `JSON.stringify` and a reviver beyond `builtins.json.MAX_DEPTH` (200,000 levels). `JSON.parse` has no limit of its own.
- **`Date`:** local time comes from `time.localtime`. A local time that is skipped or repeated uses the offset from before the transition. `toString` writes the host's zone abbreviation (`EST`) where V8 writes a long name. `getTimezoneOffset` is in whole minutes, as in V8. `Date.parse` takes the specification's format, what `toString`, `toUTCString` and `toISOString` write, and the common forms with a month name or slashed numbers; it is stricter than V8 with anything else (`"Jan 2"`, `"12"`), and ignores strings over 200 characters.

Known gaps: `Intl`, what ES2026 adds (`Math.sumPrecise`, `JSON.rawJSON`, the reviver's source context, `Array.fromAsync`). On CPython 3.11 to 3.13 case conversion and `normalize` use an older Unicode than the parser's 17.0.0 tables. Single calls into C (case conversion, `sorted`, `str.find`) on huge inputs cannot be stopped while they run.

## Promises and jobs

`Promise` is complete: the constructor, `then`, `catch`, `finally`, `all`, `allSettled`, `any`, `race`, `resolve`, `reject`, `try`, `withResolvers` and `@@species`. The abstract operations are in `js.python.runtime.promises`, the built-ins in `js.python.builtins.promise`.

**The object.** A `PromiseObject` holds its state (`pending`, `fulfilled`, `rejected`), result, the two reaction lists and `[[PromiseIsHandled]]`. `new_intrinsic_promise_capability(realm)` makes a pending `%Promise%` with its resolving functions without running JS or needing a run; no script can tell it from `NewPromiseCapability(%Promise%)`, and module evaluation and `await` use it.

**Jobs.** A reaction or a thenable becomes a job on the agent's queue (`Agent.enqueue_job`), in the realm of the handler or `then` function (the current realm when there is no handler or its realm cannot be read, as with a revoked proxy). Nothing recurses on the Python stack: a chain of 100,000 `then`s is 100,000 jobs, one after another. `Limits.steps` and `interrupt()` stop an endless job loop, and the queue is then emptied. Settling a promise charges one step for each reaction.

**The host's part.** The agent calls `make_job_callback` when a handler or `then` function is registered and `call_job_callback` when its job runs (the spec's defaults without the hooks), and `track_promise_rejection` with `"reject"` (rejected with no handler) and `"handle"` (the first handler added later). An embedder's hooks in `js.api.HostHooks` are:

- `make_job_callback(callback)` returns any host-defined value.
- `call_job_callback(host_defined, callback, this, *args)` must call `callback` and return its result; a `ThrownError` passing through throws the same value into JS. It runs as a nested run.
- `promise_rejection_tracker(promise, operation)`, an exception of which goes to the error reporter.

**Host API** (on `Realm`): `create_promise()` returns a promise, `resolve(value)` and `reject(reason)`. `reject` also takes a `ThrowError` such as `js.TypeError("...")`. `promise_state(promise)` is `"pending"`, `"fulfilled"` or `"rejected"`, and `promise_result(promise)` the value or reason; neither marks a rejection handled. None of them runs the queue: the embedder calls `agent.perform_microtask_checkpoint()`.

**The command line** (`python -m fastenough.js`) is `js.node`'s: after the script it runs Node's event loop, with microtask checkpoints after the script and after each callback, and reports an uncaught throw or a rejection nothing handles as Node does (see "js.node: runtime, console and process").

A job keeps the script or module that was active when it was queued (`HostEnqueuePromiseJob`), which only `import()` can see. `Promise.try` returns a promise that its callback returns, as the current specification and test262 do, where Node v26.15.0 still wraps it.

**Tests.** `tests/js/python/builtins/test_promise.py` holds reaction orders that Node v26.15.0 printed. test262 `built-ins/Promise` (commit `3bdf15a6`, scenarios): 1,288 pass, 0 fail, 0 unsupported, 178 skipped (the `await-dictionary` proposal).

## Modules

ES2025 modules, with import attributes, JSON modules, `import()` and top-level `await`.

| File | What it holds |
| --- | --- |
| `runtime/modules.py` | Module, Cyclic Module and Synthetic Module Records, the module environment, loading, `Link`, `Evaluate`, `ResolveExport`, `GetExportedNames` |
| `runtime/namespace.py` | the module namespace exotic object |
| `interpreter/modules.py` | the Source Text Module Record (`ParseModule`, `InitializeEnvironment`, `ExecuteModule`), `ParseJSONModule`, `import.meta`, the `import` and `export` declarations |
| `interpreter/dynamic_import.py` | `import()`: `EvaluateImportCall`, the referrer and `ContinueDynamicImport` |
| `api_modules.py` | the `js.api` handles and the adapter from `HostHooks` |

`js.api.Realm.compile_function(parameters, body, url=)` makes a function from a body parsed by itself (`parser.parse_function_body`), so no body can close the function and no wrapper shifts its lines and columns; `js.node` compiles CommonJS files with it. Unlike V8's `compileFunction`, a strict body with a parameter named `eval` or a repeated parameter is a `SyntaxError`, as for `Function()`.

**Records.** A source text record holds its requests (specifier and attributes, without repeats), import entries and the three kinds of export entry, and `cx.script` in its code is a `ModuleScript`, a `ScriptRecord` with the module, so stack frames, template objects and `import.meta` work as for scripts. A synthetic record has its environment from the start, so a host may set its exports at any time, and runs its evaluation steps once and keeps the result.

**Imports are live** because an import binding is a `Binding` whose `value` reads the exporter's binding (`ImportBinding`), looked up on each read since in a cycle the exporter's environment does not exist yet when the import is made. The evaluator reads `binding.value` as for any declarative binding, and the binding is not mutable, so assigning is a `TypeError`.

**Loading** is the specification's `LoadRequestedModules` with a plain completion callback where it has a promise (`js.api` makes the promise). `InnerModuleLoading` keeps a stack of frames of its own, so a host that finishes a load at once only pushes a frame, in the specification's depth-first order, and a host may finish later, in any order. A referrer asks once for each request (its `[[LoadedModules]]`); giving the same module for the same specifier from different referrers is the host's module map. An import attribute the host does not list is a `SyntaxError`.

**Nothing recurses on a module graph**: linking, evaluation, `ResolveExport` and `GetExportedNames` each have a stack, and count against the step budget. `ResolveExport` remembers the results reached through local and indirect entries only (which no cycle can change), so a chain of re-exports is walked once. A chain of `export *` is still walked for each name asked through it.

**`Module.is_graph_async()`** is V8's `Module::IsGraphAsync`: after `link()`, whether the module or any module it requests, directly or not, has `[[HasTLA]]`. It is a walk of `[[LoadedModules]]` with a stack and a visited set (`is_graph_async` in `runtime/modules.py`), which changes no record and does not count against the step budget. Synthetic and JSON modules have no `await`, and `import()` is not an edge. Before linking it is a `ValueError`. `js.node` asks it to refuse `require()` of an asynchronous graph before anything runs.

**Evaluation** is `InnerModuleEvaluation`. An `Evaluate` run from inside another (a host's synthetic module doing what `require()` of an ES module does) gets a JS `Error` if it reaches a module the outer one is still evaluating. A `NotImplementedError` or a termination is not a rejection: the modules on the stack are left failed with an `Error`.

**Top-level `await`.** A module whose own code has an `await` or `for await` (`[[HasTLA]]`) runs as an async slice: `ExecuteAsyncModule` makes a promise capability and `ExecuteModule` passes it to `async_functions.async_block_start` with the module body and an execution context of its own. Such a module, and every importer of one, gets an `[[AsyncEvaluationOrder]]` (a counter; `DONE` once over) and counts its `[[PendingAsyncDependencies]]`. When an evaluation finishes, `GatherAvailableAncestors` finds the importers with none left, and they run sorted by that order: a sync one at once inside the same job, one with `await` as its own slice. A rejection goes to every importer, depth first, with the same error; each gets it only once. A cycle settles through its `[[CycleRoot]]`, whose promise is the one `Evaluate` returns for any of its modules. A module that awaits a promise that never settles leaves its importers pending. A run terminated while a module resumes leaves that module `evaluating-async` for ever; the agent runs on. All the walks have their own stacks.

**`import()`** makes a promise at once; a bad specifier, options or import attribute (`TypeError`) rejects it before the host is asked. The referrer is `GetActiveScriptOrModule`: the module, else the script (`js.Script`, with the `url` of `evaluate_script`), else the realm (`url` `None`: no script on the stack and none when the job was queued, as when a host settles a promise whose handler is `eval`). A job has the script or module that was active when it was queued. `eval` code, and the functions made in it, have the caller's referrer (`EvalRecord`). One deviation: `Function()` code takes the referrer of whoever calls it (in a job, of whoever queued it), where the specification gives it that of the `Function` call. `HostLoadImportedModule` gets a plain callback; `ContinueDynamicImport` loads the graph, then in a job links and evaluates, then resolves with the namespace in another, so a second `import()` of an evaluated module takes two ticks more than `await` of a resolved promise would (Node's loader takes more). Every failure rejects the promise. A host that gives two modules for one request of a module referrer rejects with an `Error`.

**The API** (`js.api.modules`, [api.md](../api.md#fastenoughjs)). `compile_module`, `create_json_module` and `create_synthetic_module` give a `Module`; `load`, `link` and `evaluate` are separate steps. `realm.promise_state` and `promise_result` read the promises `load` and `evaluate` give, and `status`, `error` and `load_error` tell how it went too. A rejection nobody handles reaches `promise_rejection_tracker` as any other does. The host resolves with `load_imported_module(referrer, specifier, attributes, host_value, finish)` (`js/api/hooks.py`), where `referrer` is a `Module` or, for `import()` in a script, a `Script`. For `js.node` (ADR 0042): its built-in modules are synthetic modules whose exports it may set again later, a CommonJS file imported with `import` is a synthetic module whose evaluation runs the file and sets `default` and the names its scan found, `.json` is `create_json_module`, ES files are `compile_module`, `import.meta.url`, `dirname` and `filename` come from `get_import_meta_properties`, and `require()` of an ES module is `load`, `link`, `is_graph_async` and `evaluate` in one go with a hook that finishes at once.

## Binary data

`ArrayBuffer` (resizable buffers and `transfer` included), the twelve typed arrays and `DataView` are in `builtins/array_buffer.py`, `typed_array.py` and `data_view.py`; the buffer, the element types and the `DataView` object are `runtime/buffers.py`, the TypedArray exotic object `runtime/typed_arrays.py`. `SharedArrayBuffer` and `Atomics` wait for workers.

**Memory.** A buffer's bytes are a `bytearray` that is never resized: a resizable buffer allocates `maxByteLength` bytes at once and keeps its length apart, since a `bytearray` with an exported `memoryview` cannot be resized. Growing and shrinking zero the bytes between the old and the new length, so what a host's view wrote into a cut-off part never comes back. Bulk writes go through a `memoryview` of the storage, where a wrong length raises instead of resizing it. The bytes of all of an agent's live buffers are bounded by `Limits.memory`, or by 1 GiB (`MAX_BUFFER_MEMORY`) without one; past it, allocating throws `RangeError: Array buffer allocation failed`. A detached or collected buffer gives its bytes back (one `gc.collect()` is tried first, for buffers in cycles). The bound is for buffer storage only, not for the objects around it.

**Elements.** `struct` with an explicit byte order (`memoryview.cast` has no half floats on Python 3.11), little-endian for typed arrays on every platform. Integers are cut to their width and packed unsigned; a float past the format's largest finite value becomes an infinity. Reading gives a `float` or a `BigInt`.

**The exotic object** treats a key as numeric when it is a canonical numeric string, with a shortcut for short runs of digits; a key that starts with no digit, `-`, `I` or `N` costs one test. Ordinary objects are not touched. `[[OwnPropertyKeys]]` of more than 2^24 elements is a `RangeError`, and so are `sort`, `toSorted`, `join`, `toLocaleString`, `filter` keeping that many and construction from that many iterated values: they make a Python object of each element.

**Detach and resize while running.** No length is cached. `TypedArrayObject.length()` and `DataViewObject.length()` compute it from the buffer each time (`None` when out of bounds or detached), which is the specification's "with buffer witness record" taken then, and every element access checks its index again. A method keeps the length it read where the specification does and asks again where the specification takes a new record, after conversions and callbacks.

**Work without JS** (`fill`, `indexOf`, `join`, `sort`, `set`, `slice`, `reverse`, the constructors) goes over the bytes in chunks of 4,096 elements and charges the agent for each, so the step budget and `interrupt()` reach it. The sort without a comparator is one Python `sort`, which cannot be stopped while it runs. Copies between element types convert 4,096 elements at a time, and `resize` and `ArrayBuffer.prototype.slice` are charged by the bytes they touch. An Array source whose elements no script can notice being read (dense, data properties, the built-in iterator) is read at once.

**Where engines differ.** `DataView`'s `byteLength` and `byteOffset` give 0 for a view that is detached or out of bounds, as the current draft and test262 have it; ES2025 and V8 throw a `TypeError`.

**Not wired:** ADR 0040's `HostResizeArrayBuffer` hook; a host cannot manage a resizable buffer's memory.

**The API** (`js.api.Realm`, [api.md](../api.md#fastenoughjs)):

- `create_array_buffer(data=b"", *, max_byte_length=None)` copies any bytes-like object into a new `ArrayBuffer`.
- `buffer_view(value)` gives a writable `memoryview` of the bytes of an `ArrayBuffer`, or of what a typed array or `DataView` covers, without a copy.
- `detach_array_buffer(buffer)` and `is_detached_buffer(buffer)`.

A view covers what the object covered when it was asked for. After a resize, ask again. After a detach (`transfer` copies the bytes) the old view keeps the old storage, which neither JS nor the new buffer sees, so a view never aliases a buffer it was not taken from. A typed array over host bytes is made as a script makes it, `realm.global_object.get("Uint8Array").construct(buffer)`. `js.node`'s `Buffer` will be a `Uint8Array` subclass written in JS: the host passes `create_array_buffer(data)` to its constructor, and `fs.writeFileSync` and the like take `buffer_view(value)` back.

**test262** (commit `3bdf15a6`, scenarios). All 5,368 scenarios that failed for want of typed arrays pass. `$262.detachArrayBuffer` runs the tests that include `detachArrayBuffer.js`, which were skipped before.

| Directory under `test/` | pass | fail | timeout | unsupported | skip |
| --- | --- | --- | --- | --- | --- |
| `built-ins/ArrayBuffer` | 368 | 0 | 0 | 0 | 76 |
| `built-ins/TypedArray` | 2854 | 0 | 6 | 0 | 30 |
| `built-ins/TypedArrayConstructors` | 1334 | 0 | 0 | 0 | 120 |
| `built-ins/DataView` | 1020 | 0 | 0 | 0 | 100 |
| `built-ins/ArrayIteratorPrototype` | 48 | 0 | 0 | 0 | 0 |
| `language` | 33078 | 36 | 0 | 10618 | 1283 |
| `annexB` | 1228 | 0 | 0 | 1 | 124 |
| `built-ins` without `RegExp/property-escapes` | 33490 | 21 | 24 | 322 | 12620 |

Skipped are `SharedArrayBuffer`, `Atomics` and features after ES2025; unsupported were async functions and `import()`, written in the same round (none is unsupported after the merge). The six timeouts of this step are `TypedArray/prototype/copyWithin/coerced-values-*-detached*.js`: they build hundreds of 10,000-element arrays and pass with a larger step budget. The other failures and timeouts were expected before (tail calls, `.caller`, step limit).

## Security rules

From [ADR 0021](../adr/0021-sandboxed-engine-process.md). They hold with and without the sandbox, for every engine:

1. A script never holds a Python object, only values of the engine's own types. A host object exposes the properties its specification lists and never falls back to `getattr`, so nothing leads a script to `__class__` or `__globals__`.
2. Text from a page is never turned into Python source for `exec`, `eval` or `compile`. The reference engine is an interpreter and never does (ADR 0041).

Page scripts run in the sandboxed engine process of their tab, beside the DOM; workers run in processes of their own. A library caller runs untrusted scripted pages through the `sandbox` client; running page scripts with `webapi` in the caller's own process needs an explicit argument saying the page is trusted (ADR 0040).

## RegExp, collections, Reflect and Proxy

`Proxy`, `Reflect`, `RegExp` and the String methods that use it, `Map`, `Set`, `WeakMap`, `WeakSet`, `WeakRef`, `FinalizationRegistry` and ES2025's iterator helpers, in `builtins/{proxy,reflect,regexp,map,set,weak,iterator}.py`. Each follows its sections of ECMA-262.

### Proxy

`runtime/proxy.py` holds the exotic object. Every internal method calls a trap of the handler, or forwards to the target with a `yield`, so a chain of proxies lives on the driver's stack and its length is not limited by Python's recursion. The target and the handler are read once, before the trap is looked up, since a getter of the handler may revoke the proxy halfway. There are three classes (plain, callable, constructor), so that a proxy keeps `[[Call]]` and `[[Construct]]` after revocation.

Code that must not treat a proxy as an ordinary object calls its internal methods. `IsArray` (a loop over the chain, charged to the budget) and `GetFunctionRealm` see through proxies, and are a `TypeError` on a revoked one. Code that reads `.properties` directly (`engine._describe`, which must not run JS) sees a proxy as an empty object.

### RegExp

A `RegExp` object holds its source, its flags and the compiled `Pattern`. Patterns are cached by `(source, flags)` in an LRU of 64 (sources over 10,000 characters are not cached), so a literal in a loop and the copies `split` and `matchAll` make compile once. Every match passes the running agent as the budget. `source` is escaped as V8 escapes it. Annex B's `compile` exists; the legacy static properties (`RegExp.$1`) are not in ES2025 and are not there.

A global match, replace or split calls `exec` once for each result, so the step budget bounds it. A split at a plain string builds its parts without a yield, so it charges them and throws a `RangeError` beyond 2^20 parts.

### Map and Set

`Table` (in `map.py`) is the specification's `[[MapData]]`: lists of keys and values in insertion order, where a deleted entry leaves a hole, and a dict from a `SameValueZero` key to the position (NaN has a stand-in, booleans and BigInts are tagged so that `true`, `1` and `1n` stay apart). Holes are squeezed out once they outnumber both the entries and the live cursors, which keeps deletion constant on average. An iterator, `forEach` and the set methods each hold a `Cursor`, tracked weakly, which compaction and `clear` move.

### Weak references

`WeakMap` and `WeakSet` drop an entry when Python collects its key. They are not ephemeron tables: a value that refers to its own key keeps it alive as long as the map, and entries under symbols stay. A `WeakRef` holds its target strongly. A `FinalizationRegistry` never calls its cleanup callback, which the specification allows; it keeps only the unregister tokens, weakly.

### Iterator helpers

The specification's helpers are generators. An `IteratorHelper` is a state machine (`suspended-start`, `suspended-yield`, `executing`, `completed`) whose step function is the closure's body between two yields. It was written before the engine had JS generators, and it stays since no script can tell. A termination completes the helper, so that it is not left running.

### Known gaps

- Speed: `Symbol.split` tries a match at every position, as the specification says.
- A proxy in its own prototype chain, or as a trap of itself, loops until the step budget stops it, where browsers throw a `RangeError`.
- `Iterator.from` of a string needs `String.prototype[Symbol.iterator]`, and `Object.groupBy` is with `Object`.
- Nothing after ES2025: `RegExp.escape`, `Map.prototype.getOrInsert`, `Iterator.concat` and the rest.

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
- A character test (`charsets.CharTest`) remembers its answer for the first 8,192 characters it is asked about and computes the rest each time. Compiled patterns are cached, and without the limit one subject of all of Unicode left over 100 MB behind in each.
- A required repetition that matches nothing is repeated as written: `(?:a|){9007199254740991}` runs until the budget stops it, where V8 returns at once.
- Where the text of the specification and browsers differ: `\p{Lu}` is case folded under `vi` like `\p{gc=Lu}`, as V8 does; `\p{sc=Hrkt}` is an empty set, which V8 rejects.
- Quantifier bounds above 2^53 are all 2^53; which of two bounds is larger is still decided exactly.

## test262

`fastenough.js.test262` runs test262 on any engine of `js.api`, as test262's `INTERPRETING.md` says: each test in a new agent and realm, sloppy and strict as its flags ask, with the harness files as separate scripts before it, `print` and a `$262` with `createRealm`, `evalScript`, `global` and `detachArrayBuffer`. Each scenario's result is `pass`, `fail`, `unsupported` (the engine raised `NotImplementedError`), `timeout` (a step budget of 20 million; 120 seconds is only a safety net, so that the outcome does not depend on the machine's load), or `skip` (features after ES2025 including the `regexp-buffer-boundaries` proposal, and the host features `$262` lacks: `host-gc-required`, `IsHTMLDDA`, `SharedArrayBuffer` and `Atomics`). It uses only `js.api`, so it imports nothing else (`tests/test_dependencies.py`).

```sh
.venv/bin/python tools/fetch_test262.py              # ~/.cache/fastenough/test262 at TEST262_COMMIT
.venv/bin/python tools/js_test262.py ~/.cache/fastenough/test262 test/language/expressions -j 4
.venv/bin/python tools/js_test262.py ~/.cache/fastenough/test262 --update
```

**Module tests** (`flags: [module]`) are compiled with `compile_module`, the URL being the path in the checkout. A load hook, for `import` and for `import()` (from a script too), resolves `./` specifiers against the importer (the test's own path for code without a URL, such as `$262.evalScript`'s), inside the checkout, with one module map for each scenario (the test itself in it, since many tests import themselves), and takes the attribute `type: "json"`. A negative test's error must also come in its phase: `parse` from `compile_module`, `resolution` from loading or linking, `runtime` from evaluation.

**One helper is replaced** (`test262/natives.py`). `buildString` of `harness/regExpUtils.js` joins the code points of a RegExp test in a JS loop over up to 1.1 million of them (26 µs each), which used up the step budget before any matching, so the 441 generated property escape tests measured the loop and not property escapes. The harness file runs as shipped, then `ApiExecutor` sets the global `buildString` to a host function with the same results: `loneCodePoints`, then each `[start, end]` range, lone surrogates included, returned as one character per code point (a high surrogate followed by a low one is a pair in the engine, as when JS joins them). The other helpers and the harness's line numbers stay. A call takes at most about four million code points (a `RangeError` past that), and nothing is cached: building is small beside converting and matching. It is replaced only if the SHA-256 of the function's source is the known one; otherwise a note goes to stderr and the harness runs as shipped, so a newer test262 cannot differ unnoticed (then check the new source and update the hash). `--original-harness` runs it as shipped. The six directories that use the file (811 files, 1,622 scenarios, all passing) take about 31 minutes with `-j 4`, the slowest file 40 s, and the largest worker peaks at 165 MB of RSS.

On `test/language/{module-code,import,export}`, `expressions/import.meta` and `expressions/dynamic-import` (1,760 files, scenarios) after `import()`, top-level `await` and async functions: 1,729 pass, none fail, 859 skip (features after ES2025) and 81 are unsupported (async generators 63, `for await` 18). Those 81 pass since async generators were merged. The runner performs a microtask checkpoint after a module test's evaluation, so that a top-level `await` finishes before the module's error is read.

The expected failures of the reference engine are `tests/js/conformance/test262_expected_failures.txt`, `path [scenario]` lines in groups, each under `#` lines that name the cause. With `-j N` the tests run in N worker processes, each limited to 1 GiB of address space (`--memory`; that counts what is reserved, not only what is resident, and a worker reserves about 270 MB and uses under 100 MB on the RegExp tests that build strings of all of Unicode; so a runaway test is a `MemoryError`, counted as that test's failure, rather than a visit from the out-of-memory killer), each marked on Linux as the first to be killed if the machine runs out all the same (`oom_score_adj` 1000, pool workers only), and in UTC (`--tz`, so that the expected failures are the same everywhere; `Date` tests fail in zones whose old offsets have seconds, such as Asia/Jakarta before 1924, in V8 too). A worker that dies anyway has its unfinished files run again one at a time, and the one it dies on fails. A run prints the unexpected failures and the tests that now pass, and exits with status 1 if there are any; `--update` rewrites the file for the paths run, keeping every entry that still fails in its group and adding new ones under `# Not sorted yet`. Choose `-j` by the memory there is as well as by the cores. The full run took 37 minutes with `-j 4` (2026-12-30), all its processes together at most 961 MB of RSS.

A run also prints its slowest files (`--slowest N`, 10 by default) and keeps each file's time in `.fastenough-times.json` in the checkout, where every worktree finds it, also when it is interrupted (`test262/times.py`). The next run starts the slowest files first, in tasks of at most 50 files (fewer when there are few files for each worker) or about 10 seconds, so that no worker is left alone with a slow file at the end; a file without a time counts as 0.2 s. The times only decide the order, never a result, and a run of some paths leaves the others' times.

The runner was checked with Node 26.15.0 as the executor (a throwaway `vm` host): 77,510 scenarios passed and 1,539 failed, all from known V8 deviations (tail calls, `with` assignment order, call expressions as assignment targets) or from the `vm` host (dynamic `import()`, `detachArrayBuffer`).

## Internal structure

```
fastenough/js/
  __init__.py         get_engine, available_engines, re-exports from api
  __main__.py         python -m fastenough.js: --test262 here, the rest to node/cli.py
  api/                Engine, Agent, Realm, values, errors, templates, hooks, limits
  python/             the reference engine
    engine.py         create_engine: js.api's protocols over the runtime
    parser/           lexer, parser, ESTree-shaped nodes
    interpreter/      the driver loop and evaluation generators
    runtime/          object model, abstract operations, environments, realms
    builtins/         one file per built-in family
    regexp/           the regular expression engine
  test262/            the test262 runner, for any engine of js.api
  node/               the Node-compatible runtime (round 4)
    cli.py            the command line, read as Node reads its own
    runtime.py        Runtime: the agent, realm, built-ins and bindings
    errors.py         Node's system errors (ENOENT and the like) for bindings
    resolve.py        Node's module resolution (require, package.json exports)
    loop.py           Node's event loop: timers, immediates, nextTick, microtasks
    bindings/         NAME.py: the host functions internalBinding('NAME') gives
    lib/              Node's built-in modules in JS (path.js, internal/*.js)
```

## Standalone usage

```sh
python -m fastenough.js                                                   # REPL on a terminal (or -i); stdin script when piped
python -m fastenough.js app.js                                            # or - for standard input
python -m fastenough.js -e "console.log([1, 2, 3].map(x => x * 2).join(','))"   # 2,4,6
python -m fastenough.js -p "2 ** 10"                                      # 1024
python -m fastenough.js --test262 CHECKOUT [PATHS]                        # tools/js_test262.py
```

A script has Node's `console`, `process` (with `argv`, `env`, `exit` and the rest), timers and event loop (see "js.node: runtime, console and process"). `-p` prints the value with `util.inspect` after the `nextTick`s and microtasks of the script. An uncaught exception, or a rejection nothing handles, is written to standard error as Node writes it, with status 1. With no script and no `-e`/`-p`, `python -m fastenough.js` enters the interactive REPL when standard input is a terminal (or `-i`/`--interactive` is given) and runs standard input as a script when piped. I/O in the loop is still missing.

```python
from fastenough import js

realm = js.get_engine().create_agent().create_realm()
print(realm.evaluate_script("[1, 2, 3].map(x => x * 2).join(',')"))  # 2,4,6
```

## js.node: modules

CommonJS as Node 26.15.0 has it: `require`, `require.resolve`, `require.cache`, `require.main`, `require.extensions`, `module`, `exports`, `__filename`, `__dirname`, JSON files, cycles, and the `module` built-in (`Module`, `createRequire`, `builtinModules`, `isBuiltin`). The main file is resolved as `node FILE` resolves it, and `-e`, `-p` and standard input get `require`, `module`, `exports`, `__filename` (`[eval]` or `[stdin]`) and `__dirname` (`.`).

How it is built:

- `js/node/resolve.py` is Node's resolution in Python (relative and absolute paths, `node_modules` lookup, `package.json` `main`, `exports`, `imports`, self-reference, `type`), over a small file system interface and with no `js` import, so that the ES module resolver can reuse it. It reads each `package.json` once per program. Its failures carry Node's codes and messages.
- `js/node/bindings/modules.py` (`internalBinding('modules')`) resolves, reads and compiles. Only strings and functions cross.
- `lib/internal/modules/cjs/loader.js` is the loader, in JS so that a `require` inside a module nests only in the program. `lib/module.js` exports its `Module`. `Module._load`, `Module._resolveFilename` and `Module._extensions` are looked up at call time, so packages can patch them. The loader is loaded on first use; `-e` defines `require`, `module` and `exports` as lazy accessors.
- A module that does not parse keeps the parser's frames (`Runtime.remember_syntax_error`), which would otherwise be lost on the way through the loader.

The expected behaviour is Node's: `tests/data/js-node/modules/` holds the programs, the trees and what Node prints for them, with the scripts that remake it.

Differences from Node:

- A main file with another extension than `.js` and ES module syntax (`node main.foo`) is a `SyntaxError`; Node says `ERR_UNKNOWN_FILE_EXTENSION`.
- The default conditions are `require`, `node` and `default`; Node also has `module-sync` and `node-addons`.
- Native addons are refused.
- `NODE_PATH` and the global folders (`~/.node_modules`, `~/.node_libraries`, the install's `lib/node`) are not searched; `Module.globalPaths` is empty and `require.resolve.paths` does not list them.
- A `package.json` `main` that does not exist falls back to `index.js` without Node's deprecation warning. No deprecation warnings at all (`module.parent`, trailing-slash `exports`).
- An `imports` entry naming a built-in (`"#fs": "fs"`) loads it; Node 26 fails with `ERR_INVALID_URL_SCHEME`.
- A JSON `SyntaxError` is the file name and our `JSON.parse` message, not V8's.
- A syntax error has Node's file, line, source line and caret, but our parser's message (`unexpected ';'` where V8 says `Unexpected token ';'`).
- `Module.wrapper` and `Module.wrap` can be read, but changing them does not change how modules are compiled (in Node it also turns syntax detection off). Of the `module` built-in's properties, `_stat`, `_pathCache`, `_readPackage`, `_findPath`, `_initPaths`, `_preloadModules`, `runMain`, `register`, `registerHooks`, `syncBuiltinESMExports`, `findPackageJSON`, `findSourceMap`, `SourceMap`, `getSourceMapsSupport`, `setSourceMapsSupport`, `constants`, `enableCompileCache`, `flushCompileCache`, `getCompileCacheDir` and `stripTypeScriptTypes` are missing, as is `-r`/`--require`.
- Each `require` resolves again (only `package.json` files are cached), so a file removed after it was first required no longer resolves.
- About 1,250 `require` calls can be nested before the `RangeError` (each takes several of the 10,000 JS frames).
- The loader takes the intrinsics it needs when it is first loaded, which may be after a program changed them, and `requireBuiltin` uses `Map.prototype` methods.

### ES modules

ES modules from files, as Node 26.15.0 runs them: static and dynamic `import` of files, packages (`exports`, `imports`, self-reference, the legacy `main`), built-ins (`default` and a name for each own enumerable key), JSON with `with { type: 'json' }`, CommonJS files (`default` and `'module.exports'` are `module.exports`, the other names are what `cjs_lexer` finds, re-exports followed), `data:` URLs of JavaScript and JSON, `import.meta` (`dirname`, `filename`, `main`, `resolve`, `url`), top-level `await` (an entry module that never settles ends with status 13), and `import()` from CommonJS, `-e` and `-p` code. `process.argv[1]` is the main file's absolute name as written.

Syntax detection: a `.js` file or one with no extension, with no `type` in its `package.json`, or `-e` and standard input code, that does not parse as CommonJS but does as a module, runs as one (`require()` detects too, see below). A main or imported file in a package (outside `node_modules`) gets Node's `MODULE_TYPELESS_PACKAGE_JSON` warning, once for each `package.json`. A CommonJS file that parses is parsed once: what is compiled to find the format of an imported file is kept for the CommonJS loader (`Runtime.precompiled`). `--input-type=module` and `--input-type=commonjs` set the type of `-e` and standard input.

How it is built:

- `EsmResolver` (end of `js/node/resolve.py`) is `ESM_RESOLVE` and `ESM_FILE_FORMAT` over URLs, with the CommonJS resolver's `package.json` cache and `exports`/`imports` matching, the conditions `node`, `import` and `default`, and Node's codes and messages, "Did you mean to import" included.
- `js/node/esm.py` (`EsmLoader`, `runtime.esm_loader`) is the module map and the host hooks. The load hook only resolves, reads and compiles; the engine walks and evaluates the graph, so its depth nests no host calls. CommonJS and built-in modules are synthetic modules. Nothing of it loads until a program uses a module.
- The loop asks `EventLoop.at_end` before the `exit` event, which is how an entry module still waiting gives status 13.

The resolution tests compare with `tests/data/js-node/esm/expected.txt`, written by Node (`make.mjs`).

Differences from Node:

- No loader hooks: `module.register`, `module.registerHooks`, `--import`, `--loader` and `syncBuiltinESMExports` are not there.
- An import attribute other than `type` is the engine's `SyntaxError`, not `ERR_IMPORT_ATTRIBUTE_UNSUPPORTED`.
- The default conditions lack Node's `module-sync` and `node-addons`. Native addons, WebAssembly and TypeScript files are refused, `data:` takes only JavaScript and JSON, and `--preserve-symlinks` is not there.
- A file that failed to parse or read fails again with the same error object; Node makes a new one.
- The warning for an unsettled top-level `await` names the entry module but no line or caret.
- Syntax and link errors have our parser's words, and a missing export's caret is under another column. Errors of the loader have no `node:internal` frames.
- `--input-type` takes only `module` and `commonjs`, and is ignored for a script file, which Node refuses.
- `import.meta.resolve` takes one argument.
- A built-in's named exports are the keys our built-in has when first imported.

### CommonJS and ES modules together

Both directions follow Node 26.15.0. `tests/data/js-node/interop/` holds the programs, what Node prints for them, and the scripts that remake it.

**`import` of a CommonJS file** gives `default` (which is `module.exports`, also under `__esModule`), `module.exports` and the names found in the source. The names are read once, when the module is evaluated; later changes to the exports are not seen. `js/node/cjs_lexer.py` finds them without running the file, as Node's lexer (merve, the successor of `cjs-module-lexer`) does: the assignments, `Object.defineProperty` forms and reexports that Babel, TypeScript, esbuild and hand-written packages use, with the same quirks (a differential run over about 2,600 files of npm packages and random input gave the same result). It is a single pass over the text with no parse tree: a 9 MB file takes about 0.5 s, and 5 MB of dense punctuation written to be slow up to 3 s.

**`require()` of an ES module** (`.mjs`, a `.js` or extensionless file under `"type": "module"`, or a detected one) loads, links and evaluates its graph through the ES module loader, all at once, in `bindings/modules.py`. It gives the namespace object, or the value of its `"module.exports"` export when it has one. A namespace with a `default` export and no `__esModule` export comes as a second namespace that adds `__esModule: true`, with live bindings, as in Node. `require.cache` and `module.children` hold these modules like any other. A graph with top-level `await` is `ERR_REQUIRE_ASYNC_MODULE`, found with `Module.is_graph_async()` after linking, so that nothing of it runs; so is one that `import` has evaluated already.

`ERR_REQUIRE_CYCLE_MODULE` is for a `require` of a module that is being evaluated, and for a graph that `require` loads and that imports a module being evaluated or a CommonJS file that is running. The second kind is found by the load hook, which `Module.load`'s `host_value` tells that it loads for `require`: before anything runs, and before the check for `await`. A later `require`, when the cycle is over, works.

**Syntax detection** happens where the loader compiles (`Module.prototype._compile`): a file compiles as CommonJS first, and only when that fails is it parsed as a module, so a CommonJS file is parsed once. It applies to a `.js` or extensionless file with no `type` of `module` or `commonjs`, to a file with an unknown extension, and to `_compile` without a format. It prints no warning, as Node; what such a module imports warns as any `import` does. A failure over `import`, `export` or `import.meta` reports the module parser's error, any other the CommonJS one. A file that has to be CommonJS (`.cjs`, `"type": "commonjs"`) and looks like a module gets the "Failed to load the ES module" warning.

A `require` of an ES module runs the module from a host function, so a chain of them (a CommonJS file requires an ES module that imports a CommonJS file that requires the next) nests host calls. The 17th link throws `RangeError: Too many nested calls from host code`; Node has no such limit.

Differences from Node:

- Right after `import()` of a module with top-level `await`, Node is still loading it and says `ERR_REQUIRE_ESM_RACE_CONDITION`; loading is synchronous here, so it is `ERR_REQUIRE_ASYNC_MODULE`.
- A `require` of a linked ES module that imports one still being evaluated (a sibling in the graph of the program's `import`, say) fails with an `Error` without a code, from the engine's `Evaluate`; Node runs it.
- When a module of the graph was linked earlier, an `import` in it of a running CommonJS file is found only when it is evaluated, and the message names the file alone.
- A `require` of a file that imports a CommonJS module in a circle gets no "non-existent property" warnings.
- `--experimental-print-required-tla` does not exist, although the message of `ERR_REQUIRE_ASYNC_MODULE` names it, as Node's does.
- A `SyntaxError` of a required ES module or of a file that did not parse either way has our parser's message, and stack traces name the loader's own frames differently.

## js.node: runtime, console and process

### `error.stack`

This part is in the engine (`runtime/error_stack.py` and `builtins/error.py`), so every script has it. As V8, every error made by an `Error` constructor or thrown by the engine has an own accessor property `stack` (not enumerable, configurable), and `Error.captureStackTrace(object, constructorOpt)` puts the same one on any object. Making an error only notes its frames, one tuple each; the text is made on the first read, when `Error.prepareStackTrace(error, callSites)` runs if it is a function (read without invoking getters) and otherwise the header (`name: message`, as `Error.prototype.toString`) is computed and may run getters. `Error.stackTraceLimit` (10) bounds the frames; a value that is not a number, or deleting it, makes `stack` `undefined`, and 0 leaves the header (or an empty CallSite array for `Error.prepareStackTrace`). The setter keeps the accessor and stores the value. Each CallSite shares one prototype per realm and provides `getFileName`, `getLineNumber`, `getColumnNumber`, `getFunctionName`, `getFunction`, `getThis`, `getTypeName`, `getMethodName`, `isNative`, `isToplevel`, `isEval`, `isConstructor`, `isAsync`, `isPromiseAll`, `getPromiseIndex`, `getScriptNameOrSourceURL`, `getEvalOrigin`, `getScriptHash`, and `toString`.

Differences from Node 26.15.0:

- No frames of built-ins (`at Array.map (<anonymous>)`, `at gen.next (<anonymous>)`), no `at async f` frames of awaiting async functions (`CallSite.isAsync()`, `isPromiseAll()` are always `false` and `getPromiseIndex()` is `null`), no `[as name]`, `eval` and `Function` code is named by its script URL without `eval at ...` in default `stack` strings, and `getEvalOrigin()` for `new Function(...)` names the call site rather than the construction site.
- Every stack a test compares has fewer frames than Node's, which adds its own `node:internal` frames below the program's. A `stack` that `Error.prepareStackTrace` makes a non-string is shown as Node shows it (the error's `toString`, then the value), and an uncaught error whose `stack` getter throws prints its `toString` and the `--trace-uncaught` hint; an unhandled rejection of such an error gets no source line.
- V8 infers a name for a function from what it is assigned to (`Foo.prototype.run = function () {}` gives `at Foo.run`); here it is `at Foo.<anonymous>`.
- A class without a constructor of its own has the place `(<anonymous>)`.
- The message of an error the engine throws is this engine's wording.

### `util` and `console`

`lib/internal/util/inspect.js` is `util.inspect` and `util.format`, written in JS with Node 26.15.0 as the oracle (`tests/js/node/runtime/data/inspect.mjs`). `lib/console.js` writes through the `stdio` binding (a lone surrogate as U+FFFD) and loads `inspect` only for a value that is not a string or a number. `util` has `format`, `formatWithOptions`, `inspect`, `promisify`, `callbackify`, `inherits`, `deprecate`, `isDeepStrictEqual`, `types`, `stripVTControlCharacters` and `styleText`; `TextEncoder` and `TextDecoder` only if the globals exist. `require('util/types')` and `require('sys')` work.

Differences from Node 26.15.0:

- A proxy cannot be told from its target through `js.api`: it is inspected as its target, and `util.types.isProxy` is always false.
- The entries of a map or set iterator are not shown (`[Set Iterator] {  }`), and a module namespace's are not special.
- A regular expression is coloured as one piece, without Node 26's highlighting.
- A value nested more than 1000 levels deep is cut with Node's "Inspection interrupted" text.
- `util.inspect` takes about a millisecond for each array element or property on the reference engine.
- A built-in takes the intrinsics it uses when it is first loaded, not when the program starts, so a program that replaces them first can change it.

### The event loop and timers

`loop.py` is Node's loop in Python: the timers that are due, the **poll** phase (blocking in `selectors.DefaultSelector.select(timeout)` until the next timer, or polling with timeout 0 when `setImmediate` callbacks or completions are pending), and then the immediates queued before that phase. The poll phase dispatches registered I/O file descriptors (`IoHandle`) and a worker-thread completion queue (`JobHandle`) woken via a non-blocking `os.pipe()`. Worker threads never touch the realm or run JS: they return Python values or `OSError`s, and the loop thread converts them and calls one JS callback. Both `IoHandle` and `JobHandle` support `ref()`/`unref()` and keep `_alive()` true while referenced. After the script and after each callback it runs the `process.nextTick` queue, then a microtask checkpoint, until both are empty, and then deals with the rejections nothing handled. The loop ends when nothing referenced is left; if `process` is loaded it emits `beforeExit` (which may add work) and `exit`. The timer queue is in Python and the callbacks are called from it, so that no host function calls JS that calls back into it. `EventLoop.clock` and `EventLoop.sleep` (milliseconds) can be replaced, so tests of timers take no time (the fake clock path is used when no I/O sources or pending jobs exist).

`fs` callback and `fs/promises` operations (`lib/internal/fs/utils.js`, `bindings/fs.py`) run their system calls on a lazy worker thread pool sized from `UV_THREADPOOL_SIZE` (default 4, clamped `1..1024`), reading large files in chunks on the worker and delivering callbacks and promise resolutions in the poll phase (`fs.exists`, `fs.read`, and `fs.write` callback wrappers in `lib/fs.js` still schedule via `setImmediate`). An idle worker holds no job: a job refers to its `Runtime`, and the pool shuts down only when the `Runtime` is freed.

Pipes, FIFOs, sockets and terminals are read and written on the poll phase without blocking (`lib/internal/stream_base.js` over `bindings/stream_wrap.py`): a `Duplex` that watches its descriptor only while it wants data or has a write unfinished, gives chunks of at most 64 KiB, and has `ref()`, `unref()`, `bytesRead` and `bytesWritten`. `process.stdin` (when fd 0 is a pipe or a terminal), the pipes of `spawn` and the channel of `fork` use it, and a child's exit is a `pidfd` in the same poll (a waiting thread where there is none). What still blocks: `process.stdout` and `process.stderr` writes, `spawnSync` and the other `*Sync` calls, and a `process.stdin` that is a file, which is read as `fs` reads, on worker threads. A descriptor the program shares with others (fd 0, when it is not a terminal, which is opened again instead) is non-blocking only from the first read until the program ends.

`setTimeout`, `setInterval`, `setImmediate`, their `clear*`, `Timeout` and `Immediate` objects, `timers` and `timers/promises` work, with Node's `TimeoutOverflowWarning`, `TimeoutNegativeWarning` and `TimeoutNaNWarning`. `queueMicrotask` checks its argument as Node does.

### `process`

`process` is an `EventEmitter` (`lib/internal/process/main.js`), loaded when first used. It has `argv`, `argv0`, `execPath` (the Python interpreter), `execArgv`, `env` (writes go to `Runtime.env` as strings), `exit`, `exitCode`, `cwd`, `chdir` (on `Runtime.cwd`, never the host process), `platform`, `arch`, `pid`, `ppid`, `version` (`v26.15.0`), `versions`, `release`, `hrtime`, `uptime`, `memoryUsage`, `nextTick`, `stdout`, `stderr`, `stdin`, `emitWarning`, `title`, `features`, `config`, and the events `beforeExit`, `exit`, `warning`, `uncaughtException`, `uncaughtExceptionMonitor` and `unhandledRejection` (Node's default `throw` mode).

Differences from Node 26.15.0:

- Filesystem watchers and `dgram` are not implemented yet.
- No `rejectionHandled` event.
- A `process.nextTick` costs about 0.2 ms on the reference engine.
- `stdout` and `stderr` are `Writable`s whose writes happen synchronously and always return true. Each write reaches the fd at once (`bindings/stdio.py` flushes it), as Node writes synchronously, so text comes in order with what the program or a child writes to the fd itself and shows during a busy loop. A reader that went away makes `write EPIPE` an `'error'` of the stream (from `console` too), which ends a program that does not handle it, as in Node.
- `versions` holds `node`, `unicode` and `fastenough`, `release` has only `name` and `lts`, `features` and `config` are minimal, and `process.title` does not rename the process.
- `memoryUsage()` gives the peak resident size as `rss` (0 on Windows) and 0 for everything else.
- Timers are kept by time of expiry, not in Node's lists per duration. A callback here takes longer than in V8, so which of a short timer and an immediate comes first can differ, as it can in Node under load.
- `structuredClone` does not exist.
- A stack frame of a timer callback is not named `Timeout._onTimeout`, and the frames under `[eval]` that are Node's own (`[eval]-wrapper`) are not there.
- The report of an uncaught exception has no source lines of Node's own files (Node shows them for an error thrown inside `node:`), and no `--trace-uncaught` or `--trace-warnings` flags, though their hints are printed.
- A syntax error's message is this engine's wording.
- An `ERR_` code is shown in the header of a stack by `util.inspect` and the report, but is not part of `error.stack`.
- `ERR_INVALID_ARG_TYPE` for `emitWarning` says "one of type Error or string" where Node says "of type string or an instance of Error".

## js.node: events, path, buffer, fs and os

These five core built-in modules ship in `src/fastenough/js/node/lib/` with native bindings in `src/fastenough/js/node/bindings/`, loaded lazily through `requireBuiltin` and `lazyGlobals`. Bytes cross between JS and Python only through `realm.create_array_buffer` and `realm.buffer_view`, never through JS arrays. Relative paths in `path.resolve` and `fs` resolve against `runtime.cwd` (`internalBinding('host').cwd()`), never Python's process working directory.

- **`events`** (`lib/events.js`): `EventEmitter` (both `class extends EventEmitter` and `EventEmitter.call(this)` subclassing), `on`/`addListener`, `prependListener`, `once`, `prependOnceListener`, `off`/`removeListener` (including unwrapping `once` wrappers), `removeAllListeners`, `emit` (running over a copied listener list so mutations during an emit do not affect the current call), `listeners`, `rawListeners`, `listenerCount`, `eventNames` (including symbols), `setMaxListeners`/`getMaxListeners`, `defaultMaxListeners` (10), `MaxListenersExceededWarning` (once per event name, emitted only if `globalThis.process.emitWarning` exists), `newListener` and `removeListener` events, `error` handling with `ERR_UNHANDLED_ERROR`, `errorMonitor`, `captureRejectionSymbol`, `captureRejections` (property only, no async rejection capturing), `events.once(emitter, name, { signal })`, `events.on(emitter, name, { signal, close })` (an async iterator; `highWaterMark` and `lowWaterMark` are not supported), `events.listenerCount`, `events.getEventListeners`, `events.getMaxListeners`, and `events.setMaxListeners`.
- **`path`** (`lib/path.js`, `lib/path/posix.js`, `lib/path/win32.js`, `lib/internal/path.js`): both `path.posix` and `path.win32` always exist and cross-link (`path.posix.win32 === path.win32`), with the default selected from `internalBinding('host').platform`. Implements `basename`, `dirname`, `extname`, `format`, `parse`, `isAbsolute`, `join`, `normalize`, `relative`, `resolve`, `toNamespacedPath`, `_makeLong`, `sep`, and `delimiter`, including UNC paths, drive letters, and `\\?\` / `\\.\` prefixes on Win32.
- **`buffer`** (`lib/buffer.js`, `bindings/buffer.py`): `Buffer` as a `Uint8Array` subclass (`FastBuffer` -> `Buffer.prototype` -> `Uint8Array.prototype`), `Buffer.from`, `alloc`, `allocUnsafe` (64 KiB pool), `allocUnsafeSlow`, `concat`, `byteLength`, `isBuffer`, `isEncoding`, `compare`, `of`, `copyBytesFrom`, `poolSize` (65536), deprecated `new Buffer()` and `SlowBuffer`, `kMaxLength`, `kStringMaxLength`, `INSPECT_MAX_BYTES`, `constants`, `atob`, `btoa`, `isUtf8`, and `isAscii`. Supports `utf8`, `hex`, `base64`, `base64url` (forgiving decoding), `latin1`/`binary`, `ascii`, and `utf16le`/`ucs2` (case-insensitive), plus `toString`, `toJSON`, `equals`, `compare`, `copy`, `fill`, `write`, `slice`/`subarray` (sharing memory), `indexOf`/`lastIndexOf`/`includes`, `swap16`/`32`/`64`, the `read`/`write` integer (8/16/32 bit, 1..6 byte LE/BE, `Uint` and `UInt` spellings), `Float`/`Double`, and `BigInt64`/`BigUInt64` families, and `Symbol.for('nodejs.util.inspect.custom')`. `Buffer`, `atob`, and `btoa` are registered in `lazyGlobals`.
- **`fs`** (`lib/fs.js`, `lib/fs/promises.js`, `lib/internal/fs/utils.js`, `bindings/fs.py`): synchronous API (`readFileSync`, `writeFileSync`, `appendFileSync`, `existsSync`, `accessSync`, `statSync`, `lstatSync`, `fstatSync`, `readdirSync`, `mkdirSync`, `mkdtempSync`, `rmSync`, `rmdirSync`, `unlinkSync`, `renameSync`, `copyFileSync`, `realpathSync`, `realpathSync.native`, `readlinkSync`, `symlinkSync`, `linkSync`, `chmodSync`, `utimesSync`, `truncateSync`, `ftruncateSync`, `openSync`, `closeSync`, `readSync`, `writeSync`, `fsyncSync`, `Stats`, `Dirent`, `constants`), the matching callback API (`readFile`, `writeFile`, `appendFile`, `exists` with Node's single-argument callback and `util.promisify.custom`, `access`, `stat`, `lstat`, `fstat`, `readdir`, `mkdir`, `mkdtemp`, `rm`, `rmdir`, `unlink`, `rename`, `copyFile`, `realpath`, `realpath.native`, `readlink`, `symlink`, `link`, `chmod`, `utimes`, `truncate`, `ftruncate`, `open`, `close` with optional callback, `read`, `write`, `fsync`), and `fs.promises` / `require('fs/promises')` (via a lazy getter on `fs`) with `FileHandle` (`fd`, `read`, `write`, `readFile`, `writeFile`, `stat`, `close`, `[Symbol.asyncDispose ?? Symbol.for('nodejs.asyncDispose')]`) and `constants`. Accepts string paths, `Buffer`s, and objects with `href` and `protocol === 'file:'` (plus `FileHandle` in `fs.promises.readFile`/`writeFile`/`appendFile`). Reports system errors through `errors.system_error` with Node's syscall names and libuv descriptions. Async operations validate arguments (synchronously for the callback API, inside the promise for `fs.promises`), run the synchronous binding inside a `setImmediate` turn, and keep the event loop alive while pending.
- **`os`** (`lib/os.js`, `bindings/os.py`): `EOL`, `platform`, `type`, `release`, `arch`, `homedir` (reading `runtime.env['HOME']` first on POSIX), `tmpdir` (over `runtime.env`), `hostname`, `cpus`, `availableParallelism`, `totalmem`, `freemem`, `uptime`, `loadavg`, `endianness`, `userInfo`, `networkInterfaces`, `constants`, `devNull`, `machine`, and `version`.

Known differences from Node 26.15.0:

- **Shared `internal/errors.js` formatting**: Base `ERR_INVALID_ARG_TYPE` formats capitalized class names (`EventEmitter`, `EventTarget`, `Buffer`, `Uint8Array`, `AbortSignal`, `URL`) with `"of type"` / `"one of type"` instead of Node's `"an instance of"`; Base `ERR_INVALID_ARG_VALUE` formats values with `String(value)` rather than `util.inspect`, so empty buffers print `""` instead of `"<Buffer >"` and null bytes stay `\0` instead of `\x00`; Base `ERR_OUT_OF_RANGE` formats BigInts without `_` digit separators.
- **`events`**: `EventEmitter.captureRejections` is a validated boolean property only (async listener rejections are not captured); `addAbortListener`, `usingDomains` domain integration, and `EventEmitterAsyncResource` are omitted; `ERR_UNHANDLED_ERROR` falls back to `String(err)` for non-Error objects until `util.inspect` is available; as in Node, `options.signal` may be any object with an `aborted` property.
- **`path`**: `path.matchesGlob` is omitted; `path.win32.resolve` on POSIX uses `host.cwd()` without Windows per-drive `=C:` environment entries (matching Node on POSIX).
- **`buffer`**: `transcode`, `Blob`, `File`, `resolveObjectURL`, and `isLatin1` are omitted; `SlowBuffer` is exported as a deprecated alias for `Buffer.allocUnsafeSlow` (Node 26 removed it); `btoa`/`atob` fall back to an `Error` subclass with `name = 'InvalidCharacterError'` and `code = 5` if `globalThis.DOMException` is not present.
- **`fs`**: callback and `fs.promises` operations run on the loop's worker threads (see "The event loop and timers"); `fs.promises` argument validation errors reject in a later turn rather than in the microtask queue. `options.signal` of `readFile`, `writeFile` and `appendFile` rejects before the work starts or when it ends, never in the middle of it. `cp`/`cpSync`, `opendir`, `watch`, `watchFile`, `glob`, `statfs`, `chown`/`lchown`, `lutimes`, `lchmod`, `mkstemp`, `mkdtempDisposable`, and `FileHandle.readv`/`writev`/`appendFile`/`truncate`/`chmod`/`chown`/`sync`/`datasync`/`utimes`/`readLines`/streams are omitted. Because `Symbol.asyncDispose` is not yet defined on `Symbol` in the engine, `FileHandle` falls back to `Symbol.for('nodejs.asyncDispose')`. `ERR_FS_EISDIR` (from `rm` on a non-empty directory without `recursive`) has `name === 'Error'` rather than `'SystemError'`, `mkdtemp` error paths use `'XXXXXX'` instead of random letters, a URL-like object (`{ href, protocol }`) is read through its `href`, where Node reads its `hostname` and `pathname` too, and on Linux `Stats.birthtimeMs` falls back to `ctimeMs` because Python's `os.stat` does not expose `st_birthtime`.
- **`os`**: `os.networkInterfaces()` returns `{}` because the Python standard library cannot enumerate interface addresses portably; `os.cpus()` reads `/proc/cpuinfo` and `/proc/stat` on Linux and falls back to `[machine, speed 0, zero times]` entries of length `os.cpu_count()` on other platforms.

## js.node: the REPL, assert and text encoding

- **`TextEncoder` and `TextDecoder`** (`lib/internal/encoding.js`, `bindings/encoding.py`, registered in `lazyGlobals` in `lib/internal/bootstrap.js` and re-exported by `util.js`): `TextEncoder` (`encoding`, `encode`, `encodeInto` into `Uint8Array`) and `TextDecoder(label, { fatal, ignoreBOM })` (`encoding`, `fatal`, `ignoreBOM`, `decode(input, { stream })` over `ArrayBuffer`, typed arrays and `DataView`), with Node's `ERR_ENCODING_NOT_SUPPORTED`, `ERR_ENCODING_INVALID_ENCODED_DATA`, `ERR_INVALID_ARG_TYPE` and `ERR_INVALID_THIS`. Decoding delegates to `fastenough.utils.encoding` (`get_encoding`, `decode`, `incremental_decoder`) for non-UTF-16 encodings and implements WHATWG UTF-16LE/BE (lone-surrogate handling, streaming surrogate pairs and `fatal` checks) in `bindings/encoding.py`.
- **`string_decoder`** (`lib/string_decoder.js`): `StringDecoder` in JS over `Buffer` for `utf8`, `utf16le` (`ucs2`), `base64`, `base64url`, `hex`, `latin1` (`binary`) and `ascii`, with `write(buffer)` holding incomplete multi-byte sequences and trailing high surrogates, and `end(buffer?)` flushing them as Node does.
- **`assert` and `assert/strict`** (`lib/assert.js`, `lib/assert/strict.js`, `lib/internal/assert/assertion_error.js`, `lib/internal/assert/comparisons.js`): `assert` (`ok`), `equal`, `notEqual`, `strictEqual`, `notStrictEqual`, `deepEqual`, `notDeepEqual`, `deepStrictEqual`, `notDeepStrictEqual`, `throws`, `doesNotThrow`, `rejects`, `doesNotReject`, `match`, `doesNotMatch`, `fail`, `ifError`, `assert.strict` and `AssertionError` (`name`, `code: 'ERR_ASSERTION'`, `actual`, `expected`, `operator`, `generatedMessage`), using `util.inspect` and line-based `+ actual - expected` diffs.
- **The REPL** (`js/node/repl.py`, the `-i`/`--interactive` and no-script branches of `js/node/cli.py`): Node 26.15.0 banner and `> ` / `... ` prompts, incomplete-input detection via `realm.compile_module`, `util.inspect` formatting with ANSI colors on terminals, `_` and `_error` with assignment locking, lazy non-enumerable built-in module globals, persistent `let`/`const` bindings, top-level `await` with declaration hoisting and promise settling on the event loop, dot commands (`.help`, `.exit`, `.break`, `.clear`, `.editor`, `.load`, `.save`), Ctrl+C once/twice and Ctrl+D handling, `readline` history (`NODE_REPL_HISTORY` / `~/.node_repl_history`) with fallback when `readline` is absent, and timers/immediates running while waiting at the prompt (`signal.setitimer` with `SIGALRM` around `readline` `input()` on POSIX TTYs so line editing stays active on the main thread, `selectors.SelectSelector` on non-readline selectable fds, and next-line firing on non-selectable streams such as `io.StringIO`). Uncaught errors in REPL timers are reported without ending the session.

Known differences from Node 26.15.0:

- **`TextEncoder` and `TextDecoder`**: legacy multi-byte encodings inherit `fastenough.utils.encoding`'s stdlib codec mappings (`gb18030`, `big5hkscs`, `cp932`, `cp949`, `euc-jp`, `iso2022_jp`), and `ISO-2022-JP` buffers streaming chunks until `stream` is false. `SharedArrayBuffer` does not exist in the engine. `TextDecoder.decode` with a bad input type uses `ERR_INVALID_ARG_TYPE('input', ..., input)` (with `"Received ..."`), where Node prints `"list"` without `"Received ..."`. Requiring `util` triggers the `globalThis.TextEncoder`/`TextDecoder` lazy getters.
- **`assert`**: `assert.partialDeepStrictEqual`, `assert.Assert` and `CallTracker` are omitted. When `assert.ok(falsy)` fails without a message inside `[eval]`, `node:...` or an unreadable path, it falls back to `assert.ok(<inspect(value)>)` / `assert(<inspect(value)>)` instead of reading the call expression from engine source. `AssertionError` object/array diffs reflect `util.inspect` differences (`FastBuffer` constructor name for `Buffer` instances, stack frames included in `Error` diffs, and `ERR_INVALID_ARG_VALUE` formatting `{}` as `[object Object]`), and `deepStrictEqual` shares `internal/util/equal`'s inability to distinguish a `Proxy` from its target.
- **The REPL**: `require('repl')` remains `ERR_NOT_SUPPORTED_YET` (`lib/repl.js` is not provided). On platforms without `signal.setitimer` / `SIGALRM` (Windows), `readline` `input()` blocks until the next line is entered before due timers run; timer output prints without redrawing the prompt (matching Node 26.14.0/26.15.0). Top-level `await` hoisting declares `let` before the async body, so a rejected `const x = await ...` leaves `x` declared as `undefined`. Uncaught REPL errors include the top-level `REPLn` stack frame rather than stripping it. There is no tab completion or eager preview evaluation.

## js.node: tty

`lib/tty.js` and `bindings/tty.py` implement `require('tty')`:

- `tty.isatty(fd)` checks `runtime.stdin`/`stdout`/`stderr` for fds `0`..`2` and `os.isatty` for higher fds, returning `false` without throwing for non-integer, negative, out-of-range or closed fds.
- `tty.WriteStream(fd)` validates the fd (`ERR_INVALID_FD`, `ERR_TTY_INIT_FAILED`) and provides `isTTY` (`true`), `columns`, `rows`, `_refreshSize()`, `getWindowSize()`, `getColorDepth(env)` and `hasColors(count, env)` following Node's `FORCE_COLOR` (including the one-time `NO_COLOR`/`NODE_DISABLE_COLORS` warning), `NO_COLOR`, `NODE_DISABLE_COLORS`, `TERM === 'dumb'`, `TMUX`, `TF_BUILD`+`AGENT_NAME`, `CI` variables, `TEAMCITY_VERSION`, `TERM_PROGRAM`, `COLORTERM` and `TERM` rules, `clearLine(dir, cb)`, `clearScreenDown(cb)`, `cursorTo(x, y, cb)`, `moveCursor(dx, dy, cb)`, `write` and `end`.
- `tty.ReadStream(fd)` validates the fd and provides `isTTY`, `isRaw`, `rawMode` and `setRawMode(mode)` (`true`, `false`, `'raw'`, `'io'`) via `termios` (libuv's raw mode, which keeps output processing; SIGTERM gives the terminal back, SIGHUP does not), saving the original terminal attributes and restoring them on `process` `'exit'` and `atexit`.
- `process.stdout`, `process.stderr` and `process.stdin` (`lib/internal/process/main.js`) are lazy getters that instantiate `tty.WriteStream` / `tty.ReadStream` when `stdio.isTTY(fd)` is true and otherwise fall back to non-TTY stream objects, so `tty.js` is not loaded unless a program reads a terminal stream or requires `'tty'`. `chalk@5` and `supports-color@10` give Node's exact bytes under `FORCE_COLOR=1`, `FORCE_COLOR=0`, piped output and a pseudo-terminal.

Known differences from Node 26.15.0:

- `WriteStream` extends `stream.Writable`, and `ReadStream` extends the fd `Duplex` of `lib/internal/stream_base.js`; neither is a `net.Socket` (socket methods and automatic `SIGWINCH` `resize` events are omitted; call `_refreshSize()` to re-read window size).
- On Windows (where `termios` does not import), `setRawMode` updates `isRaw`/`rawMode` without changing console mode.
- `new tty.WriteStream(fd)` does not validate that `fd` is writable beyond `isatty(fd)`.

## js.node: crypto

`require('crypto')` (also `node:crypto` and `import`) is `lib/crypto.js`, with its parts in `lib/internal/crypto/` and the byte work in `bindings/crypto.py`, which uses only the standard library (`hashlib`, `hmac`, `secrets`, `os.urandom`). The JS has Node's names, argument checks and errors. Bytes cross through `realm.buffer_view` and `realm.create_array_buffer`; a hash in progress is a `hashlib` object held by host functions on a JS handle. Nothing loads before a program uses it.

- **Hashes and HMAC** (`hash.js`): `createHash`, `createHmac`, `Hash` (`update`, `digest`, `copy`, `outputLength` for `shake128` and `shake256`), `Hmac`, the one-shot `hash` and `getHashes`. Digest names are Node's, its aliases and OIDs included, ignoring ASCII case: MD5, SHA-1, SHA-2 (with SHA-512/224 and /256), SHA-3, SHAKE, BLAKE2, RIPEMD-160, SM3 and MD5-SHA1, as far as Python's OpenSSL has them.
- **Random values** (`random.js`): `randomBytes` (and its old names `pseudoRandomBytes`, `prng`, `rng`), `randomFill`, `randomFillSync`, `randomInt`, `randomUUID`, `getRandomValues` and `timingSafeEqual`.
- **The Web Crypto object** (`webcrypto.js`): `globalThis.crypto` and `crypto.webcrypto` are one object of class `Crypto` with `getRandomValues` and `randomUUID`, which check their `this`. Reading the global does not load `lib/crypto.js`.
- **Key derivation** (`kdf.js`): `pbkdf2`, `scrypt` and `hkdf`, each with its `Sync` form. A callback is called with `setImmediate`, after the work has been done in the calling thread.
- **Secret keys** (`keys.js`): `createSecretKey` and a `KeyObject` of type `secret` (`type`, `symmetricKeySize`, `export` as bytes or JWK, `equals`), which `createHmac` and `hkdf` accept.

Measured on CPython 3.15.2: `-e 'console.log(1)'` takes 0.20 s and loads no crypto file, `require('crypto')` adds about 0.17 s, SHA-256 of 10 MiB through `createHash` takes 25 ms after the first run (44 ms; Node 22 ms), and one small `createHash`, `update` and `digest` costs about 1.2 ms of interpreted JS (Node: 3 us).

Known differences from Node 26.15.0:

- **No `subtle`**: `crypto.subtle` and `crypto.webcrypto.subtle` are `undefined`, and there are no `Crypto`, `CryptoKey` or `SubtleCrypto` globals.
- **Blocking work**: there is no thread pool, so `pbkdf2`, `scrypt` and `hkdf` with a callback block the program while they run, and the order of their callbacks relative to other work differs.
- **Missing functions**: ciphers, asymmetric keys, signatures, Diffie-Hellman, primes, MACs, Argon2, certificates, `KeyObject.from`, `toCryptoKey`, `getCurves`, `randomUUIDv7`, `secureHeapUsed`, `setEngine` and `setFips` exist and throw `ERR_NOT_SUPPORTED_YET` with their name; their `length` is 0. `constants` is empty (Node's are all OpenSSL flags), `getCiphers()` is empty, `getFips()` is 0 and there is no `crypto.fips`. `util.types.isKeyObject` and `isCryptoKey` are missing.
- **Digests**: Keccak, KMAC and the truncated SHA-256/192 are missing from `getHashes` and are unknown names. OpenSSL's errors have no `opensslErrorStack`, and names with a trailing space or NUL, which OpenSSL takes, are unknown.
- **Size limits**: an XOF output above 2^29 - 1 bytes, a derived key above 1 GiB and `scrypt` parameters needing more than 2 GiB throw a `RangeError`; `randomBytes` is bounded by the agent's memory limit.
- **The `crypto` global**: it is not enumerable and can be assigned (Node's is an enumerable getter without a setter). Under `-e` and `-p` it is the Web Crypto object, where Node gives the module; in the REPL it is the module, where Node gives the Web Crypto object.

## js.node: child_process

`require('child_process')` (`lib/child_process.js`, `bindings/child_process.py` over `subprocess`) provides the synchronous and asynchronous process APIs, loaded lazily on first `require`:

- **Synchronous**: `spawnSync(command, args, options)`, `execSync(command, options)` and `execFileSync(file, args, options)` with `input`, `encoding`, `cwd` (resolved against `runtime.cwd`), `env` (defaulting to `runtime.env`), `timeout`, `maxBuffer` (default 1 MiB, `ENOBUFS` on `spawnSync`), `shell` (`boolean | string`), `stdio` (`'pipe' | 'ignore' | 'inherit'` or 3-element array, writing captured output to `runtime.stdout`/`runtime.stderr` when those streams have no file descriptor), and `killSignal`. Results carry `status`, `signal`, `stdout`, `stderr`, `pid`, `output` and `error`; `execSync`/`execFileSync` throw `Command failed: ...` with `status`, `signal`, `stdout`, `stderr`, `output` and `pid` (or the `spawnSync` `ENOENT`/`ETIMEDOUT`/`ENOBUFS` error).
- **`spawn(command, args, options)`** (over `subprocess.Popen`, started on the loop thread): a `ChildProcess` with `stdin`, `stdout`, `stderr` and `stdio` as streams over the descriptor stream above, and `'spawn'`, `'exit'` (code, signal), `'close'` (once the output streams have closed) and `'error'`. `stdio` takes `'pipe'`, `'overlapped'`, `'inherit'`, `'ignore'`, `'ipc'`, a descriptor, or a stream that has one (`process.stdout`, an open `fs` stream, another child's `stdout`), also past the third entry. Options: `cwd`, `env`, `argv0`, `shell`, `detached`, `uid`, `gid`, `timeout`, `killSignal`, `signal`, `serialization`; `windowsHide` is ignored. `kill`, `killed`, `pid`, `exitCode`, `signalCode`, `spawnfile`, `spawnargs`, `connected`, `ref` and `unref` are Node's. A missing command or directory is an `'error'` (`spawn x ENOENT`); other failures to start are thrown.
- **`exec` and `execFile`** are written over `spawn`, so their child has streams, and give `(error, stdout, stderr)` when it closes, with `util.promisify.custom` returning `{ stdout, stderr }` (and attaching `.child`), `timeout`, `maxBuffer` and `signal`.
- **`fork(modulePath, args, options)`** runs `python -u -P -m fastenough.js [execArgv] modulePath args` (or `options.execPath`, without the Python options) with an IPC channel: a socket pair whose number the child gets in `NODE_CHANNEL_FD`, carrying Node's `json` serialization, one value a line, so either end can also be Node. `child.send`, `'message'`, `disconnect`, `'disconnect'`, `connected` and `channel`; in the child `process.send`, `'message'`, `process.disconnect`, `process.connected` and `process.channel`. As in Node the child waits for the channel only while something listens for `'message'` or `'disconnect'`. `silent`, `execArgv` and `stdio` are Node's. `spawn` with `'ipc'` in `stdio` gets the same channel.

Known differences from Node 26.15.0:

- A child's `stdin`, `stdout` and `stderr`, and `process.stdin` on a pipe, are the descriptor `Duplex`, not a `net.Socket` (`instanceof net.Socket` is false; Node's are sockets).
- `process.execPath` is the Python interpreter, so `spawn(process.execPath, ['script.js'])` runs Python, not JavaScript; use `fork`, whose `spawnargs` include `-u -P -m fastenough.js`.
- Passing handles is not supported (`send(message, socket)` throws `ERR_INVALID_HANDLE_TYPE`), nor is `serialization: 'advanced'` (`ERR_NOT_SUPPORTED_YET`).
- `'close'` is emitted for a child the parent disconnected from; Node 26.15.0 never emits it there.
- `disconnect` writes what was already sent before closing the channel; Node can drop it.
- The child streams are not `net.Socket`s: no socket methods, `constructor.name` is `Stream`, and `pause()` stops reading at once where Node reads on until its buffer is full.
- A child's first three pipes are pipes, not socket pairs as Node's are; those past them are socket pairs.
- `spawnSync`, `execSync` and `execFileSync` take `stdio` only for `0..2` without descriptor numbers, and not `uid`, `gid` or `argv0`.
- `windowsVerbatimArguments` is ignored, a `ChildProcess` made with `new` cannot spawn, and an object in `stdio` is shown as `[object Object]` in the error.
- Windows is untried: its pipes cannot be watched by `selectors`.

## js.node: streams

`require('stream')` (`node:stream`), `require('stream/promises')` (`node:stream/promises`), file streams, stdio streams, and hash streams follow Node 26.15.0:

- **Core stream classes** (`lib/stream.js`, `lib/internal/streams/`): `Stream` (legacy base with `pipe`), `Readable` (flowing and paused modes, `read`, `push`, `unshift`, `setEncoding` over `StringDecoder`, `pause`/`resume`, `pipe`/`unpipe` with backpressure and `drain`, `highWaterMark` in bytes (default 64 KiB) and objects (default 16), `objectMode`, `destroy`/`_construct`, `wrap`, `iterator`/`[Symbol.asyncIterator]`, `Readable.from`, and `map`/`filter`/`forEach`/`toArray`/`take`/`drop`/`reduce`), `Writable` (`write` with callbacks, `cork`/`uncork`, `end`, `_writev`, `_final`, `drain`, `prefinish`/`finish`, `close`, `writableNeedDrain` and the other state getters, `destroy`), `Duplex` (`allowHalfOpen`, `readableObjectMode`/`writableObjectMode`, `Duplex.from`), `Transform` (`_transform`, `_flush`, readable-side backpressure), `PassThrough`, and the simplified constructor options (`read`, `write`, `writev`, `final`, `destroy`, `transform`, `flush`, `construct`, `signal`).
- **Composition, lifecycle and helpers**: `pipeline` (including async generator functions and consumer functions), `finished`, `stream/promises` (`pipeline`, `finished`), `addAbortSignal`, `compose` (and `Readable.prototype.compose`), `destroy`, `isReadable`, `isWritable`, `isDestroyed`, `isErrored`, `isDisturbed`, and `getDefaultHighWaterMark` / `setDefaultHighWaterMark`, with Node's stream error codes and messages (`ERR_STREAM_PUSH_AFTER_EOF`, `ERR_STREAM_WRITE_AFTER_END`, `ERR_STREAM_DESTROYED`, `ERR_STREAM_NULL_VALUES`, `ERR_MULTIPLE_CALLBACK`, `ERR_METHOD_NOT_IMPLEMENTED`, `ERR_STREAM_PREMATURE_CLOSE`, `ERR_STREAM_UNSHIFT_AFTER_END_EVENT`, `ERR_STREAM_CANNOT_PIPE`, `ERR_STREAM_WRAP`, `ERR_MISSING_ARGS`, `ERR_ABORTED`, and `ERR_INVALID_ARG_TYPE`).
- **`fs` streams** (`lib/internal/fs/streams.js`, exported lazily from `lib/fs.js`): `fs.createReadStream`, `fs.createWriteStream`, `fs.ReadStream`, and `fs.WriteStream` with `start`, `end`, `highWaterMark`, `encoding`, `flags`, `fd`, `autoClose`, `emitClose`, `open`, `ready`, `close`, `bytesRead`, and `bytesWritten` over the `fs` callback API.
- **Stdio and `tty` streams** (`lib/internal/process/main.js`, `lib/tty.js`): `process.stdout` and `process.stderr` are `Writable`s (and `tty.WriteStream` subclasses `Writable` when the fd is a TTY) whose writes execute synchronously and always return `true`; `process.stdin` is the non-blocking descriptor stream of `## js.node: runtime, console and process` when fd 0 is a pipe or a terminal (then a `tty.ReadStream`, with `isRaw` and `setRawMode`), an `fs.ReadStream` for a file or `/dev/null`, and is made, and fd 0 touched, only when a program uses it.
- **Crypto streams** (`lib/internal/crypto/hash.js`): `Hash` and `Hmac` extend `Transform` (`write`, `end`, `read`, `pipe`, `copy`) without changing `update` and `digest`.

How it is built and measured on CPython 3.15.2:

- Everything is written in JS over `process.nextTick`, `BufferList` (`internal/streams/buffer_list.js`), `StringDecoder`, `events`, and `fs` callbacks; `stream` loads lazily so `-e 'console.log(1)'` compiles only `internal/bootstrap`, `console`, and `internal/process/registry` and keeps startup at `0.192 s` median (0.183-0.205 s).
- Piping 10 MiB from `fs.createReadStream` to `fs.createWriteStream` via `stream.pipeline` takes `825 ms` inside JS (`1.492 s` total process time; Node 26.15.0: `19 ms` in JS, `0.052 s` total).
- Real npm packages tested in scratch (`npm install --ignore-scripts`): `split2`, `concat-stream`, `readable-stream@4`, `through2@5` and `get-stream` give Node's output.

Known differences from Node 26.15.0:

- **Omitted stream helpers and methods**: `duplexPair`, `Writable.prototype.destroySoon`, `Readable.prototype.flatMap`, `every`, `some`, and `find`, and `[Symbol.dispose]` / `[Symbol.asyncDispose]` (not yet on `Symbol` in the engine) are omitted, as are `async_hooks` and domain integration.
- **Iteration helpers**: `Readable.prototype.map` and `filter` execute sequentially without a `concurrency` pool and do not pass `options.signal` to `for await`.
- **`Duplex.from`**: supports streams, `{ readable, writable }`, `Iterable`/`AsyncIterable`, strings, and `Uint8Array`; passing a function returns a basic `Duplex` rather than full Node function-to-duplex bridging.
- **`AbortSignal` validation**: as in Node, any object with an `aborted` property is accepted as a signal (`lib/internal/validators.js`, shared with `events`).
- **`fs`, `stdio` and `tty` I/O**: `fs.ReadStream` and `fs.WriteStream` run over the `fs` callback API, whose work runs on the loop's worker threads. `process.stdin` and `tty.ReadStream` are `Duplex` streams that cannot be written, not `net.Socket`s (their `constructor.name` is `ReadStream` or `Stream`), and `tty.WriteStream` extends `Writable` (so socket methods and `SIGWINCH` `resize` events are omitted). A `pause()` of `process.stdin` inside `'data'` reads on, as Node does. `process.stdout.end()` and `process.stderr.end()` finish instead of throwing `ERR_STDOUT_CLOSE`.

## js.node: URL, events, abort and structuredClone

- **WHATWG `URL` and `URLSearchParams`** (`lib/internal/url.js`, `bindings/url.py`, registered in `lazyGlobals` and re-exported by `lib/url.js`): implements the WHATWG URL Standard parser, serializer, state-override setters, UTS #46 nontransitional IDNA, `URL.parse`, `URL.canParse`, `URL.createObjectURL` / `URL.revokeObjectURL`, `URLSearchParams` (string, sequence of pairs, record, and live `URL.searchParams` synchronization, plus `size`, `delete(name, value)`, `has(name, value)`, `sort`, iteration, and `util.inspect`). Passes all 987 cases of WPT `urltestdata.json`, all 284 cases of `setters_tests.json`, and all WPT `urlsearchparams-*.any.js` tests except the `FormData` case.
- **`url` and `querystring`** (`lib/url.js`, `lib/querystring.js`): `url.parse` (with one-time `DEP0169`), `url.format` (legacy objects, strings, and WHATWG `URL` with `auth`/`fragment`/`search`/`unicode`), `url.resolve`, `url.resolveObject`, `Url`, `domainToASCII`, `domainToUnicode`, `fileURLToPath`, `fileURLToPathBuffer`, `pathToFileURL`, and `urlToHttpOptions`; `querystring.parse`/`decode`, `stringify`/`encode`, `escape`, `unescape`, and `unescapeBuffer`.
- **`DOMException`, `Event`, `CustomEvent`, `EventTarget`, `AbortController`, and `AbortSignal`** (`lib/internal/web/dom_exception.js`, `lib/internal/event_target.js`, `lib/internal/abort_controller.js`, registered in `lazyGlobals`): `DOMException` with all 25 legacy constants and code mappings; `Event` and `CustomEvent`; `EventTarget` (`once`, `passive`, `capture`, `signal`, `handleEvent` listener objects, next-tick reporting of thrown listener errors); `AbortController` and `AbortSignal` (`abort`, `timeout` via unref'd timers, `any`, `throwIfAborted`, `onabort`).
- **`structuredClone`** (`lib/internal/structured_clone.js`, registered in `lazyGlobals`): iterative explicit-stack HTML structured clone in JS over `js.api`'s intrinsics and `ArrayBuffer` helpers (`bindings/url.py`), supporting primitives, wrapper objects, `Date`, `RegExp`, `ArrayBuffer` (including resizable buffers and `transfer` detachment), typed arrays, `DataView`, `Map`, `Set`, `Array` with holes, plain objects, `Error` subtypes and `DOMException`, cycles, and `DataCloneError`.
- **Built-in module globals in `-e`, `-p`, and the REPL** (`Runtime.define_builtin_globals` in `js/node/runtime.py`, shared with `js/node/repl.py`): lazy non-enumerable getters on `globalThis` for `-e`, `-p`, `--input-type=module -e`, and the REPL (not files or stdin), with bare `crypto` in classic `-e`/`-p` bound to the `crypto` module while `globalThis.crypto` remains Web Crypto.

Known differences from Node 26.15.0:

- **`URL` and `url`**: `URLPattern` is omitted; `URL.createObjectURL` throws `ERR_INVALID_ARG_TYPE` (no `Blob`). `url.parse` error messages for `url.format` / `urlToHttpOptions` reflect base `ERR_INVALID_ARG_TYPE` formatting. `bindings/url.py` implements WHATWG URL parsing independently of `fastenough.utils.url`.
- **`EventTarget`, `DOMException`, and `AbortSignal`**: `EventTarget` keeps `currentTarget`, `eventPhase`, and `composedPath()` active across every listener during `dispatchEvent` as the WHATWG DOM Standard specifies (Node 26 resets `currentTarget` after the first listener). `QuotaExceededError` (a global `DOMException` subclass with `quota` and `requested`, as in Node 26) is what `crypto.getRandomValues` throws for more than 65,536 bytes.
- **`structuredClone`**: uses an explicit work stack so a 100,000-deep object succeeds where Node throws `RangeError: Maximum call stack size exceeded`. `Proxy` objects cannot be distinguished from their targets through `js.api`, so a proxy to a cloneable target clones as that target instead of throwing `DataCloneError`. `AggregateError` clones as `Error` without `errors`, and `SharedArrayBuffer` does not exist.
- **`-e` / `-p` built-in globals**: reading an unimplemented built-in module global (such as `dgram`) throws `ERR_NOT_SUPPORTED_YET` when its getter runs; in the REPL, `crypto` is now Web Crypto (matching Node 26, superseding the older note under `crypto` above).

## js.node: net and dns

`require('net')`, `require('dns')` and `require('dns/promises')` follow Node 26.15.0 for TCP and Unix stream sockets:

- **`net.Socket`** (a `Duplex`): `connect` in all its forms (port and host, path, options with `localAddress`, `localPort`, `family`, `timeout`, `lookup`, `autoSelectFamily` and `autoSelectFamilyAttemptTimeout`), `net.connect` and `net.createConnection`, writes before the connection is there, `cork`/`uncork`, `end` with `allowHalfOpen`, `destroy`, `destroySoon`, `resetAndDestroy`, `setEncoding`, `setTimeout`, `setNoDelay`, `setKeepAlive`, `address()` and the `remote*` and `local*` getters, `bytesRead`, `bytesWritten`, `pending`, `connecting`, `readyState`, `ref`/`unref`, the `signal` option and `new net.Socket({ fd })` over a socket's descriptor. System errors have Node's `errno`, `code`, `syscall`, `address` and `port`.
- **`net.Server`** and `net.createServer`: `listen` with a port and host, options, a path or nothing (dual-stack `::`, or `0.0.0.0` without IPv6), `close`, `address`, `getConnections`, `maxConnections` with `'drop'`, `ref`/`unref`, `listening`, and the options `allowHalfOpen`, `pauseOnConnect`, `noDelay`, `keepAlive`, `keepAliveInitialDelay`, `highWaterMark`, `ipv6Only` and `signal`. A Unix server's file is removed when it closes or the program ends.
- **`net.isIP`, `isIPv4`, `isIPv6`** and the `autoSelectFamily` defaults (`true`, 250 ms).
- **`dns.lookup` and `dns.lookupService`**, with the promise forms (also through `util.promisify`), `getDefaultResultOrder`/`setDefaultResultOrder` (`verbatim` by default) and the error code constants.

How it is built:

- `bindings/tcp.py` keeps Python `socket` objects by number and watches each with `Loop.add_io` only while something is wanted from it (reading, a connection, the rest of a write, or listening). A paused socket therefore neither reads nor keeps the program alive, and a pending connection or write keeps it alive even after `unref()`. A read takes at most 64 KiB. A write is tried at once; what is left is copied and sent when the socket is writable. Each socket has one JS function that the loop calls, so the binding never calls JS from a host function.
- `bindings/dns.py` runs `getaddrinfo` and `getnameinfo` on `UV_THREADPOOL_SIZE` worker threads of its own (`Loop.start_job`).
- `lib/net.js` and `lib/internal/net/` are the API: argument checks, errors, the stream, the server and the attempts of `autoSelectFamily`. A socket's `'close'` and the end of a half-close come through `setImmediate`, where libuv has its close and request callbacks.
- Nothing of it loads before a program uses `net` or `dns`.

Figures (CPython 3.15.2, Linux, `127.0.0.1`, both ends in one process): 100 MiB written to an echo server and read back takes 14 s (Node 26.15.0: 0.13 to 0.17 s), and 1,000 connections one after another, each getting one byte, take 24 s (Node: 0.2 s), measured on an 8-core machine with a load of about 5. The time goes into the interpreter running the stream code, about 4 ms for each 64 KiB chunk through both sockets, not into the binding.

Known differences from Node 26.15.0:

- **Not there**: `dgram`, `net.BlockList` and `net.SocketAddress` (they throw `ERR_NOT_SUPPORTED_YET`), `net.BoundSocket`, passing sockets or servers to child processes, and `cluster`.
- **`dns`**: the `resolve*` functions, `reverse`, `Resolver`, `setServers` and `getServers` need a DNS client and throw `ERR_NOT_SUPPORTED_YET`. Lookups have their own thread pool instead of sharing the one of `fs`.
- **Sockets**: no `onread` option, `setTypeOfService`/`getTypeOfService` or legacy `_connecting`, `_bytesDispatched` and `_reset`. `new net.Socket({ fd })` takes only sockets; a pipe or file descriptor throws `ENOTSOCK`. `_handle` is our own object, not libuv's wrap. `_writev` joins the chunks and sends them once, without `writev(2)`.
- **Servers**: `listen` takes no handle or `{ fd }`, and ignores `exclusive`, `reusePort`, `readableAll` and `writableAll`.
- **`[Symbol.asyncDispose]`** is missing, as the engine has no `Symbol.asyncDispose`.
- **Custom `lookup`**: an empty list of addresses is `ERR_INVALID_IP_ADDRESS`; Node throws a `TypeError` from inside `net`.
- **`AggregateError`** of several failed attempts has Node's `code` and `errors`, but `util.inspect` heads it without the `[ECONNREFUSED]`.
- **`resetAndDestroy`** of a Unix socket just closes it; Node throws `ERR_INVALID_HANDLE_TYPE`.
- **Order of events**: a socket's `'close'` runs as an immediate, not in libuv's close phase, so it can come in another order relative to immediates set in the same turn. Nothing here has `async_hooks` or diagnostics channels.
- **Platforms**: tested on Linux only.

## js.node: Web Streams

The WHATWG Streams Standard, all in JS (`lib/internal/webstreams/`, written from the standard's abstract operations), with Node 26.15.0's errors and `inspect` output:

- **Globals and `stream/web`** (the same objects, made on first use): `ReadableStream` with default and byte controllers, both readers, `ReadableStreamBYOBRequest`, `tee` (byte streams too), `values` and async iteration, `ReadableStream.from`, `pipeTo`, `pipeThrough`; `WritableStream`, its writer and controller; `TransformStream` with `transform`, `flush` and `cancel`; `ByteLengthQueuingStrategy`, `CountQueuingStrategy`; `TextEncoderStream`, `TextDecoderStream`. `stream/web` also has Node's `ReadableStreamTee`.
- **`stream/consumers`**: `arrayBuffer`, `bytes`, `buffer`, `json` and `text`, over any iterable or async iterable.
- **Bridges** (`lib/internal/webstreams/adapters.js`, loaded when first called): `Readable.fromWeb`/`toWeb` (with `type: 'bytes'`), `Writable.fromWeb`/`toWeb`, `Duplex.fromWeb`/`toWeb`, with backpressure both ways. `Readable.from` takes a `ReadableStream`, which is async iterable.
- Nothing recurses with the data: 1,000 chained transforms and 100,000 queued chunks work. A chunk through an async iterator costs 1.6 to 2 ms on CPython 3.15.2 (100,000 chunks: over 3 minutes).

Tests: `tests/js/node/webstreams/`, against tables Node printed (`data/generate.sh`) and the Web Platform Tests of `streams/` at `db49fbe8` (`tests/data/js-node/webstreams/`): 1,155 of 1,172 subtests in 65 files pass. The 17 in `expected_failures.txt` are Node's lack of the tentative `type: 'owning'` (10), no WebAssembly to make a buffer that cannot be transferred (4), `ReadableStream.from` taking a string as Node does (1), and a signal checked by duck typing as Node does (2). Three files are skipped: two need forced garbage collection, one `MessageChannel`.

Known differences from Node 26.15.0:

- **Missing**: `stream/consumers.blob` (no `Blob`; it rejects with `ERR_NOT_SUPPORTED_YET`), and moving a stream with `structuredClone`'s `transfer`.
- **Node stream helpers**: `finished`, `pipeline`, `addAbortSignal` and the `isReadable` family take Node streams only, not Web streams.
- **`pipeTo`**: each write starts in a microtask after its read, so that a long chain does not overflow. Whether a `pull` or the write of the chunk before it comes first can differ.
- **Pooled `Buffer`s**: a `Buffer` that may come from the pool (a view under 32 KiB of a 64 KiB buffer) given to a byte stream is copied, so it is not detached. Node throws `TypeError`.
- **Errors**: a `start`, `write` or other method that is not a function throws `ERR_INVALID_ARG_TYPE` where Node's `start: 1` throws a plain `TypeError`. The `constructor` of the coded errors thrown here is `TypeError` or `RangeError`, as in Node; other `js.node` errors have a subclass there.
- **`inspect`**: at depths other than the default, how far the fields of a stream are shown can differ by one level.

## js.node: http

`require('http')`: `request`, `get`, `ClientRequest`, `IncomingMessage`, `OutgoingMessage`, `Agent` and `globalAgent` (keep-alive on), `createServer`, `Server`, `ServerResponse`, `METHODS`, `STATUS_CODES`, the header validators, with Node 26.15.0's errors.

- **Parser**: `bindings/http_parser.py` is HTTP/1.x in Python, as strict as llhttp is by default (no `insecureHTTPParser`, which throws `ERR_NOT_SUPPORTED_YET`), and linear in its input. It never calls JS: each chunk gives a list of events, and body pieces are slices of the chunk. It was compared with Node's parser on a few thousand inputs, each also cut at every byte.
- **JS**: `lib/http.js` and `lib/internal/http/` (`incoming`, `outgoing`, `client`, `agent`, `server`). An `https` module builds on them: `ClientRequest` takes `createConnection`, `_defaultAgent` and an agent of another `protocol`, and `internal/http/server` exports `storeHTTPOptions`, `connectionListener`, `setupConnectionsTracking` and `httpServerPreClose`.
- **Tests**: `tests/js/node/http/`, against what Node printed (`tests/data/js-node/http/make.py`): the client against a plain Python socket server, the server against raw bytes over `net`, and both ends in JS.
- **Speed**: the interpreter sets it. On CPython 3.15.2, one small request and response with both ends in one process takes about 26 ms over a kept connection (39 ms over `https`; Node: 0.3 ms); 16 MiB takes about 2.5 s each way (Node: 0.06 s). Measured on an 8-core machine that was also busy with other work.
- **With `express` 5**: routes, `express.json`, `express.static`, `sendFile`, redirects and the error pages give Node's responses.
- **`diagnostics_channel`** (`lib/diagnostics_channel.js`): channels, stores with a `withScope` method, and `tracingChannel`. No built-in module publishes to a channel, `boundedChannel` is not there, a channel is never forgotten, and there is no `AsyncLocalStorage`.

Known differences from Node 26.15.0:

- **Missing**: `fetch`, `http2`, the `diagnostics_channel` channels of `http` itself, `WebSocket`, `CloseEvent`, `MessageEvent`, `setGlobalProxyFromEnv` and the `proxyEnv` option, `setMaxIdleHTTPParsers`, `--max-http-header-size` (`maxHeaderSize` is always 16 KiB unless an option says otherwise), and the `_http_*` module names.
- **Upgrade with a body**: a server's `'upgrade'` is emitted when the request's body has arrived, and `socket` is the connection itself. Node emits it at the head, with a stream in front of the socket.
- **Parser errors**: the same `code` and `reason`; `bytesParsed` differs for `HPE_PAUSED_H2_UPGRADE` and by one byte in a few others. `'clientError'` comes with the same fields.
- **Header lists**: a client keeps at most `maxHeadersCount` headers, and `rawHeaders` of a long response is cut to them; a list of up to 32 headers is whole, as in Node.
- **Free sockets**: a socket in an agent's pool that receives data is closed by a `'data'` listener, not by replacing the handle's reader.
- **The server's socket**: the server reads it with `'data'` listeners, where Node's parser takes the handle itself. A program that adds its own `'data'` listener sees the same bytes beside the server, and `socket.listenerCount('data')` counts the server's.
- **Order**: when a handler answers before reading the body, the request's `'end'` can come before the response's `'close'`, where Node has `'close'` first.
- **Timers**: the request and headers timeouts are checked every `connectionsCheckingInterval` against the wall clock.

## js.node: zlib

`require('zlib')` is `lib/zlib.js` over `bindings/zlib.py` (Python's `zlib`, and `compression.zstd` from CPython 3.14):

- **Streams**: `Deflate`, `Inflate`, `Gzip`, `Gunzip`, `DeflateRaw`, `InflateRaw`, `Unzip`, `ZstdCompress`, `ZstdDecompress` and their `create*` functions, as `Transform`s with `flush`, `params`, `reset`, `close`, `bytesWritten`, backpressure and `rejectGarbageAfterEnd`.
- **One call forms**: callback and `*Sync`, with `maxOutputLength` and `info`. `crc32`, `constants` and `codes`.
- **Globals and `stream/web`**: `CompressionStream` and `DecompressionStream` (`lib/internal/webstreams/compression.js`) for `deflate`, `deflate-raw` and `gzip`: a zlib stream seen as a pair of Web streams, with a plain `TypeError` for bad data, trailing data and truncated input.

Work of a stream or a callback form runs on `UV_THREADPOOL_SIZE` worker threads, the `*Sync` forms on the loop thread. Compressors write raw deflate with their own zlib and gzip headers, so that `params` works.

Figures (CPython 3.15.2, Linux, 16 MiB of text that compresses to 6 MiB; Node 26.15.0 in brackets): `gzipSync` 1.3 s (0.9 s), `gunzipSync` 0.13 s (0.12 s), `gzip` and `gunzip` with a callback 1.3 and 0.14 s (1.1 and 0.07 s), and through `pipeline` from file to file 7.0 and 10.6 s (1.1 and 0.17 s). The pipeline's time is the interpreter running the stream code for each chunk.

Tests: `tests/js/node/zlib/`, against what Node printed (`data/generate.sh`), and the Web Platform Tests of `compression/` at `db49fbe8` (`tests/data/js-node/compression/`). `expected_failures.txt` lists the Brotli subtests and those that need `WebAssembly` to make a `SharedArrayBuffer`. `compression-large-flush-output` is skipped: it passes, but takes over 8 minutes, as it inflates in JS.

Known differences from Node 26.15.0:

- **Not there**: Brotli (no standard library module), `crc32c`, and the ZIP archive API (`ZipFile`, `ZipEntry` and the rest). Brotli, `crc32c` and `'brotli'` streams throw `ERR_NOT_SUPPORTED_YET`. Zstd needs CPython 3.14.
- **Output bytes** can differ, as the compression library is Python's.
- **`params`** restarts the compressor after a sync flush, so the history is dropped and the ratio is a little worse.
- **Order**: callbacks and events of one stream that Node does not promise an order for can interleave differently. A `Writable` here emits `'finish'` synchronously after `_final`'s callback.

## js.node: readline

`require('readline')` and `require('readline/promises')` (`lib/readline.js`, `lib/readline/promises.js`, `lib/internal/readline/`):

- **Lines** from any input: every line ending, `crlfDelay`, a last line without an ending, characters split between chunks, `question` with `signal` (and `util.promisify`), `prompt`, `write`, `pause`, `resume`, `close`, `signal`, `for await`.
- **On a terminal**: the editing keys, the kill buffer with Ctrl+Y, history (also with a typed prefix) and its event, tab completion with a synchronous, callback or promise completer, wide characters, wrapped lines, `'SIGINT'`, Ctrl+D, and raw mode left at close and at exit.
- **`emitKeypressEvents`**, `clearLine`, `clearScreenDown`, `cursorTo`, `moveCursor`, and `Readline` with `commit`, `rollback` and `autoCommit`.

A stream that is no terminal is split by string methods, one pass per chunk. 10,000 lines of 31 characters take 3.4 s with `on('line')` and 9.5 s with `for await` (Node: 10 and 30 ms); the time is the interpreter's cost of an event and of an `await` for each line.

Tests: `tests/js/node/readline/`, against what Node printed, the terminal cases on a pseudo-terminal.

Known differences from Node 26.15.0:

- **Editing**: no undo (Ctrl+_), redo, yank-pop (Alt+Y) or reverse history search. Ctrl+Z emits `'SIGTSTP'` if it has a listener and otherwise does nothing: the process does not stop.
- **Screen output** is the same cursor moves in most cases, not byte for byte. Node leaves a stale row in one case of a wrapped line with wide characters, which does not happen here.
- **Internal members**: the methods and fields whose names start with `_` are not all Node's, and `Interface.prototype` has another list.
- **`Symbol.dispose`** is not in the engine; `close` is also under `Symbol.for('nodejs.dispose')`.

## js.node: tls

`require('tls')` is TLS over `net` and over any other `Duplex`, with Python's `ssl` (OpenSSL). It follows Node 26.15.0:

- **Client**: `tls.connect` in all its forms (also over an existing `socket`), `TLSSocket` (a `net.Socket`), `servername` (SNI, only when given, as Node), `ALPNProtocols`, `checkServerIdentity` and a function of your own, `rejectUnauthorized`, `session` and `'session'`, `getPeerCertificate` (also detailed), `getCertificate`, `getProtocol`, `getCipher`, `isSessionReused`, `'secureConnect'`, half-close with `close_notify`, backpressure and `timeout`.
- **Server**: `tls.createServer` and `tls.Server` with `'secureConnection'`, `'tlsClientError'`, `requestCert` and `rejectUnauthorized`, `SNICallback`, `addContext`, `ALPNProtocols`, `ALPNCallback`, `handshakeTimeout`, `setSecureContext`, session resumption, and `new tls.TLSSocket(socket, { isServer: true })` over a connection that is already there.
- **`createSecureContext`**: `ca`, `cert`, `key` (also `{ pem, passphrase }` and several pairs), `passphrase`, `crl`, `ciphers`, `ecdhCurve`, `minVersion`, `maxVersion`, `secureProtocol`, `secureOptions`, `honorCipherOrder`. Also `checkServerIdentity`, `convertALPNProtocols`, `getCiphers`, `rootCertificates`, `getCACertificates` and the `DEFAULT_*` values.

`require('https')` is the `http` client and server over it: `request`, `get`, `Agent` (with its TLS session cache, `maxCachedSessions`), `globalAgent`, `Server` and `createServer`. An agent shares a socket, and a session, only between requests with the same TLS options (`getName`, as Node writes it for strings, buffers and arrays; other objects count by which object they are). A request with its own `checkServerIdentity` never shares either. There is no proxy support (`NODE_USE_ENV_PROXY`, `proxyEnv`).

How it is built:

- `bindings/tls.py` keeps one `SSLObject` between two `MemoryBIO` per connection. JS feeds it what the transport gave and takes plaintext and bytes to send; it has no socket and never calls into JS. A chunk costs a few calls however long it is.
- `lib/internal/tls/socket.js` is the stream. `TLSSocket` has no handle of its own: addresses, keep-alive, `ref` and the like go to its transport.
- A server reads the `ClientHello` itself before OpenSSL sees it, for the server name and the protocols. So `SNICallback` can answer later, and the context is chosen before the handshake starts.
- Certificate chains are OpenSSL's to check, names are `checkServerIdentity`'s. `ssl` cannot say what is wrong with a chain it did not check, so for `rejectUnauthorized: false` the chain the server sent goes through a second, private handshake with verification on (the binding plays a TLS 1.2 server up to its `Certificate` message), and `authorized` and `authorizationError` say what OpenSSL found.
- One `ssl.SSLContext` is kept for each set of options, so equal options share their session tickets.
- `ssl` loads a certificate and key only from files. They are written with mode 0600 into a new directory only this user can read, and removed at once, also after an error. A killed process can leave them behind in that moment. No error message holds key material.
- Nothing of it loads before a program uses `tls`.

**Trust.** Without a `ca` option the roots are those of the system's OpenSSL (`ssl.SSLContext.load_default_certs`, which also reads `SSL_CERT_FILE` and `SSL_CERT_DIR`), not the Mozilla set Node bundles, so what is trusted differs from Node as the two sets do. `NODE_EXTRA_CA_CERTS` adds to them; `ca` replaces both. Certificates are checked unless the program says `rejectUnauthorized: false`: **`NODE_TLS_REJECT_UNAUTHORIZED` is ignored**, deliberately. A client `new tls.TLSSocket(socket)` is checked as `tls.connect` checks it (Node leaves that one to the program).

Figures (CPython 3.15.2, Linux, `127.0.0.1`, both ends in one process, 8 cores shared with other work, load about 7): 16 MiB written to an echo server in 64 KiB chunks and read back takes 4.9 s (`net` alone 4.1 s; Node 0.2 s and 0.09 s). 50 connections one after another take 7.8 s with full handshakes and 5.7 s resumed (`net`: 1.4 s; Node: 0.3 s and 0.15 s). Under lighter load a connection takes about 85 ms. The time is the interpreter running the stream code; the handshakes in OpenSSL are a few milliseconds.

Gaps, where `ssl` offers nothing:

- Renegotiation (`renegotiate` answers `ERR_TLS_RENEGOTIATION_DISABLED`), OCSP (`requestOCSP`, `'OCSPRequest'`, `'OCSPResponse'`), PSK, key logging (`'keylog'`, `enableTrace`), `exportKeyingMaterial`, `getFinished`, `getPeerFinished`, `getSharedSigalgs`, `getEphemeralKeyInfo`, `getTLSTicket`, `setMaxSendFragment` (returns `false`).
- Ticket keys (`ticketKeys`, `getTicketKeys`, `setTicketKeys`), `'newSession'` and `'resumeSession'`.
- The options `pfx`, `sigalgs`, `dhparam` and engine keys throw `ERR_NOT_SUPPORTED_YET`. TLS 1.3 cipher suites cannot be chosen: their names in `ciphers` are left out (a list of only those means TLS 1.3 only).
- `getX509Certificate` and `getPeerX509Certificate` (there is no `X509Certificate`).

Known differences from Node 26.15.0:

- **A bad client certificate with `requestCert: true, rejectUnauthorized: false`** ends the handshake (`'tlsClientError'`); Node accepts it with `authorized` `false`. A client with no certificate is accepted, as in Node. So a server cannot take self-signed client certificates to judge them itself unless they are in its `ca`.
- **Which verification error**: a handshake that is rejected reports OpenSSL's first failure, Node the last (an expired certificate from an unknown issuer). A lone unknown leaf is `UNABLE_TO_VERIFY_LEAF_SIGNATURE` in both.
- **Sessions** are a token in a `Buffer`: they work only in this process and with the same options, and cannot be saved. `'session'` comes once for a connection, Node's once for each ticket.
- **Messages**: OpenSSL errors read `SSL routines::wrong version number`, without Node's numbers, function names and source lines (`code`, `reason` and `library` are Node's). Certificate errors lack Node's advice about `--use-system-ca`. `checkServerIdentity` writes IPv6 addresses in full, and a host with a forbidden character is a name that does not match, without Node's own message. A server with no certificate fails with `ERR_SSL_NO_SHARED_CIPHER`, not `ERR_SSL_NO_SUITABLE_SIGNATURE_ALGORITHM`.
- **Alerts**: when a side finds the other's certificate bad it closes without sending an alert, as Node does, so the other side sees a hang up. A missing client certificate is told with an alert, as in Node.
- **`handshakeTimeout`** is Node's: a time without a byte, not a total.
- **`getPeerCertificate`** of a certificate whose fields cannot be read has only `raw` and empty names.

Python 3.11 to 3.15 give the same results (checked on each, with OpenSSL 3.5). The binding uses the private `SSLObject._sslobj.get_verified_chain` and `get_unverified_chain` (public only from 3.13). The reason texts and codes of handshake errors are those of the OpenSSL that Python was built with, so an older OpenSSL words some alerts differently (`sslv3 alert handshake failure`). Tested on Linux only.

Tests: `tests/js/node/tls/` (`https` in `test_https.py`, against Node and Python's `http.server`). `data/*_cases.js` print what a program sees and run under Node too (`data/generate.sh` makes the expected tables); `data/make_certs.sh` makes the test certificates and keys, which are public and for tests only.

## Current state

Round 2 (2026-12-28) adds evaluation. Scripts run: `realm.evaluate_script`, `eval`, `Function()` and `python -m fastenough.js`, with every ES2025 built-in except `Promise`, typed arrays, `ArrayBuffer`, `DataView` and `Intl`. Generators, async functions and modules raise `NotImplementedError`. test262 passes 53,814 scenarios of `test/language`, `test/built-ins` and `test/annexB` (table under "Evaluation"), and every failure is listed with its cause.

Round 3's first wave (2026-12-28) adds generators, promises with the host's job queue, and ES modules (source text, JSON and synthetic modules, loaded, linked and evaluated through `js.api`). test262 passes 62,210 scenarios; what is left needs async functions and `import()` (the second wave) or typed arrays.

Round 3's second wave (2026-12-28) adds `await`, async functions, async generators and `for await`, `import()` and top-level `await`, and `ArrayBuffer`, the twelve typed arrays and `DataView` with binary data in `js.api`. test262 passes 79,081 scenarios with none unsupported; the 963 failures are the step budget, proper tail calls and V8's `.caller`.

- `js.python.parser`: the lexer and parser for ES2025 and Annex B, with early errors. It passes every test262 `test/language/` file it parses (23,262 at `3bdf15a6`) and test262-parser-tests apart from its grouped expected failures.
- `js.python.regexp`: the regular expression engine, compared with Node 26.15.0 on 8,322 `exec` cases, behind the `RegExp` built-in.
- `js.python.interpreter`: the driver loop and the evaluation of the AST on it (`tools/bench_js_eval.py`: a function call costs about 11 us, a loop turn of `s += i * 2` about 3.5 us on CPython 3.15).
- `js.python.runtime` and `js.python.builtins`: the object model, the abstract operations, realms, environments, `Proxy`, and the built-ins.
- `js.api`: values, errors with stack frames, limits, the host hooks as data, the engine protocols and discovery, promises seen from the host (`create_promise`, `promise_state`, `promise_result`), and modules (`compile_module`, `create_json_module`, `create_synthetic_module`, the load hook).
- `js.test262`: the runner, for any engine of `js.api`.
- `js.node` (round 4): CommonJS `require` with Node's resolution, ES modules from files (syntax detection, `import.meta`, top-level `await`), `import` of CommonJS with its named exports and `require()` of ES modules, the REPL, `util`, `console`, `process`, timers and the event loop with its poll phase and a worker pool, `events` (with `events.on`), `path`, `Buffer`, `fs` (synchronous, callbacks on worker threads, promises and streams), `os`, `assert`, `string_decoder`, `TextEncoder` and `TextDecoder`, `crypto` (hashes, HMAC, random values, key derivation, and `Transform` streams), `tty`, `child_process` (`spawn`, `fork` with a JSON channel, the synchronous and buffered forms), `stream` and `stream/promises`, Web Streams (`stream/web`, the globals, `stream/consumers`), `net` and `dns.lookup`, `http` and `https` (client, `Agent` and server), `tls`, `diagnostics_channel`, `zlib` with `CompressionStream`, `readline`, a non-blocking `process.stdin`, `URL`, `url` and `querystring`, `EventTarget`, `AbortController`, `DOMException`, `structuredClone`, and `Error.prepareStackTrace` with CallSites; `semver`, `minimist`, `marked`, `chalk`, `nanoid`, `uuid`, `depd`, `callsites`, `split2`, `concat-stream`, `readable-stream`, `through2` `get-stream` and `express` give Node 26.15.0's output. Missing next: `fetch`, `http2`, `crypto.subtle` and ciphers, and more speed (`tools/bench_js_node.py`: 1.4 ms a chunk of a `pipeline`). A built-in that loads after a program replaced a global it takes (`globalThis.Error = 5`, then `require('fs')`) breaks, where Node's primordials keep the originals.

## Roadmap

1. ADRs 0040, 0041 and 0042 (accepted).
2. Lexer and parser with ESTree-shaped nodes, tested against test262-parser-tests (done).
3. The driver loop, object model and core built-ins, a first `js.api` (done); evaluation of the AST, the ES2025 built-ins without promises and typed arrays, `python -m fastenough.js -e`, and the test262 runner with grouped expected failures (done).
4. Generators, promises and ES modules (done); async functions, async generators, `for await`, top-level `await` and `import()`, and typed arrays, `ArrayBuffer` and `DataView` with binary data in `js.api` (done).
5. `js.node`, first set of modules (done in round 4: CommonJS and ES modules, the REPL, `util`, `console`, `process`, the loop, `events`, `path`, `Buffer`, `fs`, `os`, `assert`, text encoding), and the first milestone (reached): `semver`, `minimist` and `marked` give the same output as Node.
6. The API suite (`tests/js/api/`) complete, and an adapter for one native engine prototyped against `js.api` before it is called stable.
7. `webapi`: the WebIDL parser, templates, the HTML event loop and page scripts in the sandboxed engine process. This needs `sandbox` (ADR 0021) and style and layout invalidation after DOM mutations in `css` and `renderer`.
8. Workers, `SharedArrayBuffer`, `Intl`, the remaining Node modules.

## Open questions

- How many Python frames the parser uses per nesting level, and so its nesting limit (ADR 0041).
- Which `Intl` locales and services to ship, and how big the CLDR data may be.
- Whether the web-standard globals Node shares with browsers (`URL`, `TextEncoder`, `console`, `EventTarget`) move into a DOM-free part of `webapi` (ADR 0042).
- The list of differences from Node 26.15.0, the version `js.node` follows (`NODE_VERSION` in `node/runtime.py`).
