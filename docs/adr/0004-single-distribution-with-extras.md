# 0004. Single distribution with optional extras

- Status: Accepted
- Date: 2026-11-30
- Amended by: [0009](0009-platform-shells-extras-and-discovery.md) (`ui` extras are named after the shell: `gnome`, `macos`), [0040](0040-javascript-api-and-engines.md) (a JS engine extra installs that engine's own distribution), [0043](0043-page-driver-and-front-ends.md) (no `gnome` extra: the Linux desktop shell needs no dependency)

## Context

Modules should be usable independently, which suggests publishing each as its own distribution (`fastenough-dom`, `fastenough-js`, ...). The project is at a very early stage though: interfaces between modules will change often, and coordinating releases of several packages for every cross-module change is overhead with little benefit while there are no external users. The pure modules have no runtime dependencies, so installing all of them together costs only disk space.

## Decision

1. Publish a single distribution, `fastenough`, containing all modules as subpackages of `fastenough`.
2. The base install has no runtime dependencies.
3. Optional dependencies are grouped into extras named after what they enable, for example:
   - `fastenough[ui-sdl]`, `fastenough[ui-qt]`: GUI shells,
   - `fastenough[js-spidermonkey]`, `fastenough[js-v8]`: native JS engine backends.
4. `ui` is planned to move to its own project (for example `fastenough-browser`) depending on `fastenough`, once its dependencies grow or its release cycle diverges from the core.

A module is split into its own distribution when at least one of these holds:

- it needs dependencies that the rest of the package must not carry (the `ui` case),
- it has external users who want it without the rest and the size matters to them,
- its release cadence differs significantly from the core.

## Consequences

- One version number, one changelog, one test run for the whole core.
- Users who only want `dom` still install the other pure modules. This is acceptable because they have no dependencies.
- Module boundaries ([ADR 0003](0003-module-boundaries-and-dependency-direction.md)) must be respected even though nothing in packaging enforces them, so that a later split is mechanical. Keeping each module's imports to its own public API makes that possible.
- If a split happens, `fastenough` can become a namespace package or keep re-exporting the split module for compatibility.
