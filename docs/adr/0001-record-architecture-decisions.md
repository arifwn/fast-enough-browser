# 0001. Record architecture decisions

- Status: Accepted
- Date: 2026-11-30

## Context

The project is being split into modules (`dom`, `css`, `js`, `net`, `renderer`, `ui`) that are meant to be reusable independently. Most of them do not exist yet. Decisions about their boundaries and dependencies will be made long before the code that depends on them is written, and contributors (human or AI agents) need a way to know why things are the way they are.

## Decision

Keep design documents in `docs/`, with an overview in `docs/architecture.md` and one document per module in `docs/modules/`. Record significant decisions as numbered ADRs in `docs/adr/`, following the process in [README.md](README.md).

## Consequences

- Changes to module boundaries, the dependency policy, packaging, or shared interfaces need an ADR, which adds a little process.
- Design documents describe the target, not just the current code, so they must be kept current as the target changes. Each module document has a "Current state" section to make the gap explicit.
