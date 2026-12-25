# 0008. Browser launcher module

- Status: Accepted
- Date: 2026-11-30
- Amended by: [0009](0009-platform-shells-extras-and-discovery.md) (shell interface, discovery and selection)
- Amends: [0003](0003-module-boundaries-and-dependency-direction.md), rule 4

## Context

The browser should start with `python -m fastenough.browser [URL]`, a name that says what it does and works without the `fastenough` script on `PATH`. Starting it means picking the right user interface for the platform: a desktop shell on Linux, macOS or Windows, an Android shell, or the terminal shell when no display is available (for example over SSH). Shells live in `fastenough.ui` and may need third-party toolkits, so they must only be imported once selected.

ADR 0003 says no module imports `ui`. A launcher has to, so it needs a place in the dependency table.

## Decision

Add `fastenough.browser`, the application entry point. It parses the command line, asks `fastenough.ui` for a shell, and runs it. It may import `ui` (and through it, everything else). Nothing imports `browser` except the package entry points: `fastenough.execute_from_command_line` (used by `fastenough` and `python -m fastenough`) delegates to `fastenough.browser.main`.

ADR 0003 rule 4 becomes: no module imports `ui`, except `browser`.

Shell selection lives in `ui`: `ui.SHELLS` maps shell names to modules, `ui.default_shells(platform)` lists the shells to try for a `sys.platform` value, and `ui.select_shell(name=None)` returns the first available one. Each shell module provides `available()` and `run(url)`, and is imported only by `ui.load_shell`. Importing `fastenough.ui` or `fastenough.browser` must not import any third-party package, which `tests/test_dependencies.py` checks.

## Consequences

- `python -m fastenough.browser`, `python -m fastenough`, `fastenough` and `fbrowse` all run the same code. (The scripts were renamed from `feb` on 2026-12-25.)
- The name `fastenough.browser` is taken by the launcher, so the headless page driver discussed in [modules/ui.md](../modules/ui.md) needs another name.
- The shell interface (`available()`, `run(url)`) is provisional. It will grow when the application core (`ui.app`) and the page driver exist, and `run` will likely take the application object instead of a URL.
- If `ui` moves into its own project ([ADR 0004](0004-single-distribution-with-extras.md)), `browser` moves with it.
