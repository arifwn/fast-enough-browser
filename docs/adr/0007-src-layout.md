# 0007. src layout

- Status: Accepted
- Date: 2026-11-30

## Context

The package lived at the repository root (`fastenough/`). With that "flat" layout, Python can import the source tree directly from the working directory, so tests and tools may run against the source instead of the installed package. That hides packaging mistakes, such as a module or data file missing from the built wheel. `--import-mode=importlib` and an editable install reduced the risk but did not remove it. The Python Packaging User Guide and pytest both recommend the `src/` layout for this reason, and moving is cheapest while the project is small.

## Decision

Move the package to `src/fastenough/`. `pyproject.toml` sets `[tool.setuptools.packages.find] where = ["src"]`. Tests stay in `tests/` at the repository root and always import the installed package (`pip install -e .`).

## Consequences

- The package cannot be imported from a checkout without installing it, so tests exercise what users get.
- Paths in documentation and tooling include `src/` (for example `src/fastenough/dom/parser.py`). Module design documents keep writing package paths as `fastenough/...`, relative to `src/`.
- A future split of `ui` into its own project ([ADR 0004](0004-single-distribution-with-extras.md)) is unaffected.
