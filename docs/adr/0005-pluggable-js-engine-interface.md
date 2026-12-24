# 0005. Pluggable JavaScript engine interface

- Status: Accepted
- Date: 2026-11-30
- Amended by: [0040](0040-javascript-api-and-engines.md) (the full interface, bindings as data, where scripts run; native engines are separate distributions, installed through the extras)

## Context

The project's default JavaScript engine is written in pure Python, so it runs everywhere but will be much slower and less complete than production engines for a long time. Users of the standalone browser should be able to choose SpiderMonkey or V8 when they are installed, and other projects should be able to use the pure Python engine as an embeddable engine on its own.

The DOM bindings (hundreds of interfaces, attributes and methods) are the largest piece of code that touches the engine. Writing them once per engine is not sustainable.

## Decision

1. Define an engine-agnostic interface, `fastenough.js.api`, covering: engine discovery and selection, realms, evaluation, errors, value conversion, host functions, host objects (property get/set/has/delete/enumerate hooks), and the microtask job queue.
2. The pure Python engine is the reference implementation of `js.api`. Native engines are separate backends (`fastenough.js.spidermonkey`, `fastenough.js.v8`) installed through extras, discovered at runtime by `js.available_engines()` and selected by name.
3. All web APIs, starting with the DOM bindings, live in `fastenough.webapi` and use only `js.api`. No code outside a backend may import engine-specific modules.
4. `js.api` stays as small as possible. Anything needed by only one backend is that backend's internal concern.

## Consequences

- One set of bindings serves every engine, and switching engines is a setting.
- `js.api` must be expressible on top of SpiderMonkey's and V8's embedding APIs, which limits what it can expose (for example, no access to the pure Python engine's internal object model). It should be checked against at least one native engine's API before it is considered stable.
- Performance-sensitive paths that cross the boundary (DOM property access from JS) go through generic hooks. If this becomes a bottleneck, `js.api` can grow an optional fast path that backends may implement.
- Python and JS object lifetimes interact through host objects. Each backend must keep DOM wrappers alive as long as JS references them, and must avoid leaking reference cycles across the boundary.
