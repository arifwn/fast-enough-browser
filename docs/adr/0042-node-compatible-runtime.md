# 0042. A Node-compatible runtime

- Status: Accepted
- Date: 2026-12-24

## Context

`fastenough.js` should be usable on its own, the way Node.js is: `python -m fastenough.js app.js` runs a program that `require`s or `import`s other files and packages from `node_modules` and uses Node's built-in modules such as `fs`, `path` and `process`. This exercises the engine without a DOM, gives developers a quick way to try it, and makes it useful outside the browser. It was planned as a separate sibling project; it now ships inside `fastenough`.

Unlike a web page, a program run this way is trusted by the person who runs it, as with Node.

## Decision

### Where it lives

`fastenough.js.node` holds the runtime, separate from the engine core. It may import `utils`, `js.api` and `net` (for `fetch` and the HTTP client modules), and uses only `js.api`, so it runs on every engine of [ADR 0040](0040-javascript-api-and-engines.md). Nothing in `js.api`, `js.python`, `webapi` or `sandbox` imports it, and the engine process of a tab never loads it; `tests/test_dependencies.py` checks both.

`python -m fastenough.js` is `js/__main__.py`, which imports `js.node` only when it runs.

### The command line

Close to Node's, so that habits carry over:

```
python -m fastenough.js [options] [script.js | script.mjs | -] [args...]
python -m fastenough.js                 # REPL
python -m fastenough.js -e "code"       # evaluate
python -m fastenough.js -p "code"       # evaluate and print
python -m fastenough.js --engine NAME   # any engine of js.available_engines()
python -m fastenough.js --test262 DIR   # the test262 runner (ADR 0041)
```

### Permissions

By default a program has the access Node gives it. Node's own permission flags are accepted and checked by the runtime: `--permission`, `--allow-fs-read=PATH`, `--allow-fs-write=PATH`, `--allow-child-process`, `--allow-worker`, plus `--allow-net` (Node has no network flag yet). As in Node, these checks are not a security boundary. `--sandbox` will run the program in a process locked with `sandbox.lock` ([ADR 0021](0021-sandboxed-engine-process.md)) to the same permissions, once that exists.

### Modules

- **CommonJS**: `require`, the module wrapper, `module.exports`, the require cache and cycles, `require.resolve`, JSON files.
- **ES modules** through the module hooks of `js.api`: static and dynamic `import`, `import.meta.url`, `import.meta.dirname`/`filename`, JSON modules with `with { type: "json" }`, top-level `await`.
- **Node's resolution**: relative and absolute paths, `node_modules` lookup up the directory tree, `package.json` `main`, `exports` and `imports` with the conditions `node`, `import`, `require` and `default`, `"type": "module"`, `.mjs`/`.cjs`, and the `node:` prefix.
- **Interop**: importing CommonJS gives its `module.exports` as the default export, and named exports found by a static scan as Node's `cjs-module-lexer` finds them; `require` of an ES module without top-level `await`, as Node 22 allows.

### Event loop

Node's order of work, written in Python: timers, pending callbacks, polling for I/O with `selectors`, `setImmediate` callbacks, close callbacks; after every callback the `process.nextTick` queue, then the microtask checkpoint. Asynchronous file system calls run in a small thread pool and post their results back to the loop, which is safe because only the loop thread enters the engine.

### Built-in modules

First set, in this order:

1. `path` (POSIX and Windows), `process` (`argv`, `env`, `exit`, `cwd`, `stdout`, `stderr`, `nextTick`, `hrtime`, `platform`), `console`, `timers`, `events`, `util` (`inspect`, `format`, `promisify`, `types`), `assert`, `url` and the globals `URL`, `URLSearchParams`, `TextEncoder`, `TextDecoder`, `queueMicrotask`, `structuredClone`.
2. `buffer`, `fs` (synchronous, callback and `fs/promises` forms, with the error codes Node gives), `os`.

Later, each with its own step: `stream`, `string_decoder`, `crypto` (what `hashlib`, `hmac` and `secrets` provide), `zlib`, `child_process`, `http`/`https` clients, `fetch`, `readline`, `worker_threads` (one process per worker, ADR 0040), `net` and `http` servers.

Out of scope: native addons, the inspector protocol, an npm client (real `npm install` fills `node_modules`), TypeScript type stripping.

Where a module behaves differently from Node, `docs/modules/js.md` lists it.

### The first milestone

Small real packages from npm, `semver`, `minimist` and `marked` at fixed versions, run under `python -m fastenough.js` with output identical to Node's. Each is vendored under `tests/data/` with its licence in `THIRD_PARTY_NOTICES` and the output of real Node committed beside it, so the test needs no Node installed; a tool regenerates the expected output where Node is available.

## Consequences

- The engine gets a way to be run and tested without a DOM, from its first built-ins on.
- The runtime is a large surface of its own (Node's modules are big, and their error codes and edge cases matter to programs). It is only as fast as the engine under it, so with the reference engine it suits small scripts and tests, not servers.
- The web-standard globals Node shares with browsers (`URL`, `TextEncoder`, `console`, `structuredClone`, `AbortController`, `EventTarget`) would otherwise be written twice, in `js.node` and in `webapi`. Whether they move to a part of `webapi` that does not need `dom` is decided when `webapi` starts; until then `js.node` holds them.
- Node changes; the version whose behaviour we follow is named in `docs/modules/js.md` and moved on deliberately.

## Alternatives considered

- **A separate distribution** (the sibling project first planned). It keeps `fastenough` smaller, but the engine would have no command line of its own, and two packages would release in step.
- **A top-level module such as `fastenough.node`.** Cleaner for the dependency table, but `python -m fastenough.js` is where users expect it, and keeping it under `js` says that it is part of the JavaScript module.
- **Deno-style permissions, denied by default.** Safer, but programs written for Node expect access, and without the sandbox the checks would not be a boundary anyway.
