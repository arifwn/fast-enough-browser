# 0027. Container queries across CSS and the renderer

- Status: Accepted
- Date: 2026-12-22

## Context

Roadmap step 11c adds CSS Conditional 5 container queries (`@container`, `container-type`, `container-name`, `container`, `style()` queries, size queries, and the `cq*` length units). Unlike media queries, container size queries and container units depend on box dimensions produced by layout, while computed styles depend on container query results and container units. Per [ADR 0003](0003-module-boundaries-and-dependency-direction.md), `fastenough.css` may not import `fastenough.renderer`, and `StyleResolver` must remain usable standalone against any tree implementing `SelectableElement`.

The feature is split into two steps: **11c-1** implements the CSS side (`fastenough.css`) plus the cross-module interface defined here, and **11c-2** implements size containment and container size feeding in `fastenough.renderer`.

## Decision

1. **Interface between `css` and `renderer`.**
   - `StyleResolver` accepts an optional keyword `container_sizes=None`: a callable `Callable[[SelectableElement], tuple[float, float] | None]` returning an element's content-box `(width, height)` in CSS pixels, or `None` when the size is not known yet (or the element has no principal box).
   - `StyleResolver` caches `container_sizes(element)` and per-element lookup/evaluation results across elements, and provides `invalidate_container(element)` so embedders can update one container's size in `container_sizes` and drop only that container's size/eval/pseudo caches and its descendants' per-element caches without re-indexing stylesheets or discarding the shared signature/cascade/computed-style caches (whose keys already record container-unit sizes and matched rule identities).
   - When `container_sizes` is `None` or returns `None` for an ancestor (or the ancestor's computed `display` is `"none"` or `"contents"`), size features against that ancestor evaluate to unknown (`None` in three-valued logic, false at the top level), and `cqw`/`cqh`/`cqi`/`cqb`/`cqmin`/`cqmax` units skip it and fall back to the small viewport size (`media.width`, `media.height`) when no eligible ancestor has a known size on the needed axis.

2. **Interleaved styling and layout in the renderer (step 11c-2).**
   - The renderer uses Chrome's interleaved approach rather than repeated full-document passes: `build_box_tree` stops at an element whose computed style establishes size containment (`container-type` containing `size` or `inline-size` on a box type that accepts size containment) without styling or building its descendants yet.
   - Layout computes the container's own box dimensions first (using size containment so its intrinsic size does not inspect its descendants), records its content-box `(width, height)` in the `container_sizes` table (using `0.0` for the uncontained block axis of an `inline-size` container before its children are laid out; `css` never reads an uncontained axis), and then builds the container's deferred subtree and lays out its contents.
   - Why interleaved over repeated full passes: on a hostile page with `D` nested containers (e.g. `D = 200` or `10,000`), repeated passes cost `O(D^2)` full layouts because each pass resolves one level of nesting, whereas interleaved layout is `O(N)` (`1` pass) because each container's outer size is independent of its contents. On many sibling containers, each is visited once (`O(N)`).
   - Flex, grid, tables and intrinsic sizing: `size` containers ignore descendants in both axes, so intrinsic sizing never builds their contents and they are laid out once. `inline-size` containers ignore descendants in the inline axis (`layout/intrinsic.py`), so inline-axis track/item sizing never builds children; if block-axis sizing (e.g. column flex or auto-height grid rows) lays out children at a tentative inline size and the final inline size differs, layout updates `container_sizes`, calls `resolver.invalidate_container(container)`, and rebuilds that container's subtree in place without re-indexing stylesheets or rebuilding a fresh `StyleResolver` (no cap alters results on real pages).
   - *Amendment (step 11c-2):* Earlier text in this ADR proposed rebuilding a re-laid-out container's subtree "using a fresh `StyleResolver`". A fresh resolver re-indexes every stylesheet on every call, turning a column of 2,000 `inline-size` containers into 2,000 full sheet indexes. `StyleResolver.invalidate_container(container)` keeps the rule index and shared caches while clearing only the container's size/evaluation/pseudo caches and its subtree's per-element entries.
   - Integration with `Page`, `TextBackend` and progress (ADR 0020): `Page` continues to cache one `StyleResolver` and one `BlockBox` per `(measurer, width, force_wrap, load_images)`. For `TextBackend` (`CellMeasurer`), container sizes come from the cell-snapped layout at `width = columns * 8`. A caller-supplied `Page(resolver=...)` is used as is without injected `container_sizes`. Interleaved style/layout steps execute under `Page._layout_internal`'s active `ProgressReporter` work items (`style`/`layout`) so cancellation (`ProgressCancelled`) leaves no partial layout or mutated container state cached.

3. **Size containment in layout (step 11c-2).**
   - `container-type: size` establishes size containment on both axes (`layout/intrinsic.py` returns `0.0` content contribution; auto-height paths in block, positioned, flex, grid and table layout treat content height as `0.0`, honouring `min-*`/`max-*` and `aspect-ratio`) and establishes an independent formatting context.
   - `container-type: inline-size` establishes size containment on the container's inline axis only (`layout/intrinsic.py` ignores children in the inline axis while block auto-height lays out children normally) and establishes an independent formatting context.
   - Standalone `contain` and `content-visibility` properties remain rejected in 11c-2; only `container-type` triggers size containment.

4. **Style-sharing caches.**
   - Container query outcomes alter matched rules and thus `MatchedRule` identities in the cascade signature, so `cascaded_values` and `computed_style` sharing caches stay sound for `@container` rule matching without special casing.
   - Container units (`cqw`, `cqh`, `cqi`, `cqb`, `cqmin`, `cqmax`) depend on ancestor container sizes not named in `(signature, id(parent), is_root)`. `_compute_style` tracks a bitmask of container-unit axes read during computation (`_cq_axes`); styles with `_cq_axes == 0` use the existing 3-tuple cache entry unchanged, while styles that read container units store a per-resolved-axis-size sub-map in `_style_cache` so siblings in the same container still share styles while elements in different-sized containers never alias.
   - Registered custom properties (`@property`) track container-unit dependencies in `css/_registered.py` (`CQ_*` flags) so `initial-value` rejects `cq*` units and `Registry.value` keys its cache by the resolved container axis sizes when those flags are set. Unregistered custom properties store raw tokens and do not depend on container sizes.

5. **Out-of-scope draft features and their evaluation.**
   - `scroll-state(...)`: parsed and kept in `@container` preludes (matching Chrome 158) and always evaluates to unknown (`None`, so `not scroll-state(...)` is also unknown and false at the top level) because there is no scroll, sticky-stuck, or snap state model.
   - `container-type: anchored`: accepted in `container-type`, `container`, and `CSS.supports()` (matching Chrome 158), with no anchor-positioning evaluation.
   - CSSOM `CSSContainerRule.matchContainer()` and dynamic style invalidation remain out of scope for `fastenough.css`.

## Alternatives

- **Repeated full-document passes (`O(D^2)` on nested containers):** Simpler to wire into `Page`, as `build_box_tree` stays a separate pass before layout, but quadratic (`D + 1` full style + layout passes) on deeply nested containers.
- **Disabling style sharing whenever `@container` or `container-sizes` is present:** Penalizes every element on pages using `@container` even when most elements do not use `cq*` units. Keying a secondary sub-map only for styles that read `cq*` units preserves full sharing everywhere else and still shares across siblings inside the same container.

## Consequences

- Until step 11c-2 lands, `Page` passes `container_sizes=None` (so size queries are false and `cq*` units resolve to the small viewport) and `container-type` has no layout containment effect, while `@supports (container-type: size)` becomes true and `style()` / named `@container` queries work immediately.
- `StyleResolver` gains `container_sizes=None` without breaking `css`'s independence from `dom` and `renderer`.
- `StyleResolver` assumes `container_sizes` does not mutate for an element already queried unless `invalidate_container(element)` is called after updating it.
