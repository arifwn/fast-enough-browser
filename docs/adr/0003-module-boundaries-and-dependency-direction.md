# 0003. Module boundaries and dependency direction

- Status: Accepted
- Date: 2026-11-30
- Amended by: [0008](0008-browser-launcher-module.md) (rule 4: `browser` may import `ui`), [0021](0021-sandboxed-engine-process.md) (new module `sandbox`), [0040](0040-javascript-api-and-engines.md) and [0042](0042-node-compatible-runtime.md) (`js.node` may import `net`), [0043](0043-page-driver-and-front-ends.md) (new module `driver`)

## Context

Modules are meant to be used independently: someone should be able to use `dom` without a JavaScript engine, `js` without a DOM, and `renderer` without a GUI. That only holds if dependencies between modules are limited and point in one direction. A few pairs are naturally entangled: the DOM needs selector matching for `querySelector` while the CSS cascade needs to walk the DOM, and JavaScript needs DOM bindings while the DOM must not need JavaScript.

## Decision

The allowed dependencies are:

| Module | May import |
| --- | --- |
| `utils` | stdlib only |
| `css` | `utils` |
| `dom` | `utils`, `css.selectors` |
| `net` | `utils` |
| `js` | `utils` (`js.node`: also `net`; see ADR 0042) |
| `webapi` | `utils`, `css`, `dom`, `net`, `js.api` |
| `renderer` | `utils`, `css`, `dom` |
| `driver` | `driver.page`: `utils`, `css`, `dom`, `renderer`; `driver.navigator`: `utils`, `net` (ADR 0043) |
| `ui` | anything |

Rules that resolve the entangled pairs:

1. **`css` works against an element protocol**, not against `dom` classes. `dom` elements implement the protocol. `css` never imports `dom`, so `dom` can depend on `css.selectors` without a cycle.
2. **JavaScript bindings live in `webapi`**, which depends on both `dom` and `js.api`. Neither `dom` nor `js` knows about the other. Bindings are written against `js.api` only, never against a specific engine.
3. **Fetching is injected.** `dom`, `css` and `renderer` never import `net`. They accept loader callables or report discovered resources to the caller.
4. **No module imports `ui`.**
5. Cross-module calls go through each module's public API (names exported from its `__init__.py`), not through internal submodules, except for the documented `css.selectors` and `js.api` entry points.

## Consequences

- Each module can be tested and reused with only its allowed dependencies installed and imported.
- Some indirection is required: protocols in `css`, host-object specs in `js.api`, loader callables in `renderer`. These are small interfaces and should stay that way.
- An import-linter style check (a test that parses imports, or a tool such as `import-linter` as a dev dependency) should enforce this table once more than one module has code.
- Changing this table requires a new ADR.
