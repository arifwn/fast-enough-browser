# 0040. The JavaScript API and its engines

- Status: Accepted
- Date: 2026-12-24
- Amends: [0005](0005-pluggable-js-engine-interface.md), [0004](0004-single-distribution-with-extras.md) (an engine extra installs a separate distribution)

## Context

[ADR 0005](0005-pluggable-js-engine-interface.md) decided that every engine sits behind one interface, `js.api`, and that `webapi` is written against it once. It left the interface as a sketch: realms, evaluation, host functions, generic host objects with get/set hooks, and a job queue. That sketch is enough for `1 + 2` and a `log` function. It is not enough for the pages the browser has to run to be useful, such as Google Search and Gmail, and the first engine written against a small interface tends to fix its shape.

Three things are now required of the interface:

1. **Other engines.** An engine written in a faster language (Rust, through a Python extension) or an adapter around an existing engine (SpiderMonkey, V8, QuickJS) must be able to implement `js.api` without anything in `webapi` changing.
2. **Completeness.** Everything a large application such as Gmail needs from its engine must be expressible through `js.api`, even though the pure Python engine will run such an application very slowly.
3. **A reference.** The pure Python engine is the reference implementation of `js.api`: where the API leaves something to the engine, the reference engine's behaviour is the expected one, and other engines are tested against it.

The engine runs inside the sandboxed engine process of [ADR 0021](0021-sandboxed-engine-process.md), and a Node-compatible runtime ([ADR 0042](0042-node-compatible-runtime.md)) runs on the same interface.

## Decision

### Packages

| Package | Holds | May import |
| --- | --- | --- |
| `fastenough.js.api` | The interface: protocols, value types, errors, templates, engine discovery | `utils` |
| `fastenough.js.python` | The reference engine ([ADR 0041](0041-reference-engine-execution-model.md)) | `utils`, `js.api` |
| `fastenough.js.node` | The Node-compatible runtime ([ADR 0042](0042-node-compatible-runtime.md)) | `utils`, `js.api`, `net` |
| other distributions | Native engines, for example `fastenough-js-spidermonkey` | `js.api`, their bindings |

Native engines are separate distributions, so each can release with the engine it wraps and build its own wheels. The extras of [ADR 0004](0004-single-distribution-with-extras.md) stay as the way to install them: `fastenough[js-spidermonkey]` depends on `fastenough-js-spidermonkey`.

`webapi` and `js.node` use only `js.api`, never `js.python`, so both run on every engine. `import fastenough.js` imports neither `js.node` nor any native engine.

Engines are found through the entry point group `fastenough.js_engines`, as shells are ([ADR 0009](0009-platform-shells-extras-and-discovery.md)): each entry names a factory, `js.available_engines()` lists them, and `js.get_engine(name="python")` loads one. Inside the sandboxed engine process the engine is named, not passed as an object, and is loaded before the process locks itself (ADR 0021).

### What the interface models

ECMAScript's own structure, so that engines map onto it directly:

- **Engine.** Creates agents. Reports its name, version and which optional parts it implements (`Intl`, `SharedArrayBuffer`, and so on).
- **Agent.** One heap, one microtask queue, one thread of execution at a time. Every realm of an agent can hold objects of every other: a same-origin `<iframe>` is a second realm of its parent's agent, and scripts pass objects between them synchronously. A worker is a separate agent in a separate process (see below). Whether an agent may block in `Atomics.wait` is set when it is created, as ECMA-262's `[[CanBlock]]`.
- **Realm.** A global object, its intrinsics, and its module map. `realm.evaluate_script(source, url=...)`, `realm.compile_module(...)`, `realm.global_object`.
- **Values.** `undefined` is `js.Undefined`. `null` is `js.Null`, booleans are `bool` and strings are `str`. A JS string crosses as `str` with each lone surrogate kept as a surrogate code point, and a valid surrogate pair as the one code point it stands for. A Number comes out as `float`; an `int` or `float` goes in as a Number. A BigInt is `js.BigInt`, an `int` subclass. Symbols and objects are opaque handles (`js.Symbol`, `js.Object`) valid only in their agent. A script never holds a Python object (ADR 0021, rule 1). A JS value never comes out as `None`, so a Python function that falls off its end returns `None`, and that is `undefined`: `None` is accepted as `undefined` wherever a value goes in. Templates declare each attribute's and operation's WebIDL return type, so `webapi` returns Python values and the template turns them into JS values, `null` included.
- **Errors.** A JS exception reaching Python is `js.ThrownError`, carrying the thrown value, its message and a stack of structured frames (function name, URL, line, column). A host function throws into JS by raising `js.ThrowError(value)` or one of `js.TypeError`, `js.RangeError` and the other native error types. A `js.ThrownError` that passes through a host function (the function called JS, which threw, and did not catch it) rethrows its original JS value. Any other Python exception raised by a host function goes to the agent's error reporter, and the script sees a plain `Error` whose message does not include the Python text.

### Bindings are declared as data

`webapi` holds hundreds of interfaces. If each property access called a Python function chosen by the engine through generic hooks, a fast engine would gain little: the call into Python would dominate. So `js.api` takes a description of each interface, built from its WebIDL, and every engine builds its own objects from it:

- An `InterfaceTemplate` names the interface, its parent, its constants, its attributes (getter and optional setter callables), its operations (callables with their argument counts), its static members, and its iterable, maplike or setlike declaration.
- It carries the WebIDL extended attributes that change object behaviour: `[Global]`, `[LegacyUnforgeable]`, `[Replaceable]`, `[LegacyOverrideBuiltIns]`, `[LegacyUnenumerableNamedProperties]`, `[LegacyNoInterfaceObject]`, `[LegacyFactoryFunction]`, `[LegacyWindowAlias]` and `[Exposed]`.
- Indexed and named properties are a template's property handlers (get, set, delete, own keys), so live collections stay live.
- Overload resolution and argument conversion are WebIDL's and are done once, in `webapi`, so every engine converts arguments the same way. An engine may do them itself if it gives the same results.
- `realm.wrap(python_object, template)` returns the one JS object for that Python object in that realm, creating it on first use. The engine keeps the wrapper alive while JS can reach it, and lets cycles that run through Python and JS objects be collected.

The generic `HostObjectSpec` of ADR 0005 stays, for objects no template describes: the `WindowProxy`, whose target changes when its frame navigates, and the cross-origin `Window` and `Location` objects. `document.all` is an ordinary template with a flag for ECMA-262's `[[IsHTMLDDA]]` slot, which makes it falsy and `typeof` `"undefined"`.

### Host hooks

Every host-defined operation of ECMA-262 (its "host hooks summary") is a hook the embedder may set on an agent or a realm. With none set, the engine does what the specification gives as the default.

| ECMA-262 hook | Used for |
| --- | --- |
| HostMakeJobCallback, HostCallJobCallback | Carrying the incumbent settings object into promise callbacks (HTML) |
| HostEnqueueGenericJob, HostEnqueueTimeoutJob | Jobs the engine needs run later, such as `Atomics.waitAsync` |
| HostEnqueueFinalizationRegistryCleanupJob | Running `FinalizationRegistry` callbacks as a task, never from the collector |
| HostPromiseRejectionTracker | `unhandledrejection` and `rejectionhandled`, Node's warnings |
| HostLoadImportedModule, HostGetImportMetaProperties, HostFinalizeImportMeta, HostGetSupportedImportAttributes | `<script type=module>`, import maps, dynamic `import()`, `import.meta`, `with { type: "json" }`, Node's resolution |
| HostEnsureCanCompileStrings, HostGetCodeForEval | Content Security Policy and Trusted Types for `eval` and `new Function` |
| HostEnsureCanAddPrivateElement | Refusing private fields on the `WindowProxy` and other host objects |
| HostResizeArrayBuffer, HostGrowSharedArrayBuffer | Resizable buffers whose memory the host manages |
| HostHasSourceTextAvailable | `Function.prototype.toString` |

**The microtask queue belongs to the engine**, one first-in first-out queue per agent, so HostEnqueuePromiseJob is not a hook. The host adds its own microtasks to the same queue with `agent.enqueue_microtask(callback)`: `queueMicrotask` and mutation observer delivery (`dom.set_mutation_microtask_hook`). The host decides when the queue runs (`agent.perform_microtask_checkpoint()`), and does the rest of HTML's checkpoint itself. The host owns everything else that waits: the HTML event loop in `webapi`, Node's loop in `js.node`. No engine runs an event loop.

### Binary data

`ArrayBuffer`, `SharedArrayBuffer`, typed arrays and `DataView` are visible to Python as `memoryview`s of the engine's own memory, without a copy, so `fetch` bodies, `TextDecoder`, canvas pixels and Node's `Buffer` do not pay one. The API can create buffers from Python bytes, detach them (`postMessage` transfer) and read whether they are detached. Structured serialization (`postMessage`, `structuredClone`) is an engine operation that produces a value made of plain data plus buffer handles, so it can cross the pipe between processes.

### Limits and interrupts

An agent takes limits when it is created: a step budget, a memory budget and a call depth. `agent.interrupt()` may be called from any thread. The step check is also where the engine reports progress, inside a `"script"` work of [ADR 0020](0020-progress-reports-and-cancellation.md), and where a cancel takes effect. An exceeded budget or an interrupt ends the running script with a termination that no `catch` or `finally` in it can see; the call that started the script raises `js.Terminated`. `js.Terminated` is a `BaseException`, so that host code catching `Exception` cannot swallow it, and it stays set: a run around a host function that caught it stops at its next step anyway. If no script is running, `agent.interrupt()` stops the next one, as V8's `TerminateExecution` does. Exceeding the call depth is an ordinary `RangeError`, as in every browser. What a "step" and a byte are is the engine's own; only the reference engine's are deterministic.

### Where scripts run

JS runs in the engine process of its tab, beside `dom`, `css` and `renderer` (ADR 0021). The process is the sandbox, and it is also what takes script work off the browser process's interpreter lock. JS is not moved into a process of its own: calls between JS and the DOM are synchronous and very frequent, and a round trip over a pipe measured about 66 µs against 0.5 µs for a call inside the process, about 130 times as much.

Each dedicated, shared or service worker, and each Node `worker_threads` worker, is an agent in a process of its own, with the same lock as its page. `postMessage` crosses the pipe as a structured serialization; a `SharedArrayBuffer` is shared memory mapped into both processes.

Workers and agent clusters are created by the browser process (or by the `sandbox` host for a library caller), because a locked process cannot start another; the engine process asks for one with a message. How `Atomics.wait` and `Atomics.notify` work across two locked processes is an open question for the step that adds workers.

The way to run an untrusted scripted page from a library is the `sandbox` client (ADR 0021), which starts the locked engine process. `renderer` and `webapi` do not import `sandbox`, so they cannot choose it themselves: running page scripts with `webapi` in the caller's own process needs an explicit argument that says the page is trusted, because Python cannot contain a hostile script inside one process.

### How the interface is kept honest

- `tests/js/api/` is one test suite, run once for every installed engine, that every engine must pass. It covers the hooks, the templates, wrapper identity and collection, binary data, limits and interrupts, and error conversion.
- Each engine has a test262 run with its own list of expected failures.
- Before `js.api` is marked stable, an adapter for one native engine (SpiderMonkey or QuickJS) is prototyped against it, and whatever does not map is changed. Until then `js.api` is provisional and may change without notice.
- Error messages and the `stack` string's format are the engine's own and are not normalized. The structured frames of `js.ThrownError` are the same for every engine.

## Consequences

- An engine written in Rust, or an adapter, only has to implement `js.api` and pass the API suite and test262; `webapi`, `js.node` and the browser stay as they are.
- `js.api` is much larger than ADR 0005's sketch. Every hook and every template field is something each engine must implement, and the API suite has to cover all of it.
- Building bindings from WebIDL means `webapi` needs a WebIDL parser and the specifications' IDL files, which have their own licences, recorded in `THIRD_PARTY_NOTICES`.
- Wrapper identity and collection across the boundary is the hardest part for every engine. In the reference engine it is Python's own garbage collector; in a native engine it needs that engine's tracing hooks.
- Workers and `SharedArrayBuffer` need the ADR 0021 messages and shared memory between locked processes, so they come after the sandbox host.
- A host function that calls back into JS (`dispatchEvent` inside a listener) nests a second run of the engine inside the first. Engines count such nesting against a limit of its own, lower than the call depth, which also ends in a `RangeError`.
- Library callers who run page scripts pay for a process, about 0.3 s to start (ADR 0021), unless they opt out.

## Alternatives considered

- **Keep ADR 0005's generic hooks only.** Simplest to write, but every DOM property access costs a Python call chosen by name, so no faster engine could help much.
- **A C ABI instead of a Python one.** It would let a native engine call the DOM without Python in between, but the DOM is Python, so the call into Python happens anyway, and a C ABI cannot be written with the standard library alone.
- **Model `js.api` on V8's or SpiderMonkey's embedding API.** Mapping it onto the other native engines and onto the reference engine would be harder than mapping all of them onto the specification's own structure.
- **JS in its own process, apart from the DOM.** It isolates more, but every DOM access becomes a pipe round trip (see above).
