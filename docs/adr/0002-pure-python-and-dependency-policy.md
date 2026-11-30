# 0002. Pure Python and dependency policy

- Status: Accepted
- Date: 2026-11-30

## Context

The goal is a browser that runs anywhere Python runs, including headless, console-only and constrained environments, and whose parts can be reused in other projects. Native dependencies work against both goals: they need wheels for every platform and Python version (`pygame` was already dropped because it had no Python 3.15 support), they can be unavailable on mobile or exotic platforms, and they force their weight onto anyone who only wants one module.

Some parts cannot reasonably avoid platform dependencies. A GUI needs a windowing toolkit, and wrapping SpiderMonkey or V8 means depending on their bindings.

## Decision

1. `dom`, `css`, `js` (the API and the pure Python engine), `net`, `renderer`, `webapi` and `utils` depend only on the Python standard library and on each other as allowed by [ADR 0003](0003-module-boundaries-and-dependency-direction.md). They contain no C extensions.
2. Third-party dependencies are allowed only in:
   - `ui` shells,
   - optional JS engine backends (`js.spidermonkey`, `js.v8`),
   - optional accelerators that have a pure Python fallback.
3. Every such dependency is an optional extra in `pyproject.toml` and is imported lazily, so importing a module never fails because an optional dependency is missing.
4. Development tools (pytest, ruff, data generation scripts) are not runtime dependencies and are unaffected.
5. Enforcement: `tests/test_dependencies.py` imports each core module in a subprocess and checks that it pulls in only stdlib modules and `fastenough` modules.

## Consequences

- The core modules install everywhere `pip` and Python do, and are easy to vendor.
- We implement things that libraries would otherwise provide: an HTML5 parser, a CSS selector engine, image decoders, a PNG encoder, font handling. This is a large amount of work and is accepted as part of the project's purpose.
- Pure Python is slower than native code. Performance work focuses on algorithms and data layout, with optional accelerators as an escape hatch.
- `lxml` and `cssselect`, the original parsing and selector dependencies, violated this policy and were replaced by the stdlib-based parser in `dom` and the selector engine in `css.selectors` (see [modules/dom.md](../modules/dom.md)).
