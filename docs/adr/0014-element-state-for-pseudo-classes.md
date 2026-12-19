# 0014. Element state for pseudo-classes

- Status: Accepted
- Date: 2026-12-05

## Context

Every real stylesheet uses state pseudo-classes: `:hover`, `:focus`, `:checked`, `:disabled` and friends. The selector engine raises `SelectorError` for each of them, and a style rule with one invalid selector is dropped as a whole, so `h1, a:hover { ... }` loses `h1` too. Six rules of the user-agent stylesheet are dropped the same way, among them the one that hides closed popovers.

The engine matches elements through the protocol in `docs/modules/css.md`, and ADR 0003 forbids `css` from importing `dom`, so the state has to cross that boundary through the protocol. HTML defines more than 30 state pseudo-classes. Some are pure interaction state (`:hover`, `:focus`) that `dom` cannot know: there is no input model yet. Others (`:disabled`, `:read-only`, `:checked`) are derived from attributes and the tree, and `dom` can answer those today. An embedder hosting a real page (a toolkit shell) will know the interaction states.

The old sketch in `docs/modules/css.md` had one optional method per state (`is_hovered()`, `is_focused()`).

## Decision

1. **One optional method.** The element protocol gains `pseudo_class_state(name: str) -> bool | None`. `name` is the canonical lowercase pseudo-class name without the colon, such as `"hover"`, `"checked"` or `"popover-open"`; `:-webkit-autofill` is asked as `"autofill"`. `True` or `False` decides the match. `None`, or a missing method, means "use the engine's default". The engine calls it through `getattr(element, "pseudo_class_state", None)`; an element without the method is a normal element.

2. **The hook is asked first.** For every pseudo-class added in this step the hook is asked before anything else, and the default applies only when it returns `None`.

3. **Interaction states default to false.** `:hover`, `:active`, `:focus`, `:focus-visible`, `:focus-within`, `:target`, `:popover-open`, `:modal`, `:fullscreen`, `:autofill` and its alias `:-webkit-autofill` are decided by the hook alone, and the default is false. `:focus-within` is never derived: walking the subtree per element would be quadratic on deep trees, and a host that tracks focus can answer it cheaply.

4. **Derived states ask the hook, then read the tree.** `:defined`, `:open` and the form pseudo-classes (`:enabled`, `:disabled`, `:checked`, `:default`, `:required`, `:optional`, `:read-write`, `:read-only`, `:placeholder-shown`) default to the rules of the HTML Standard, from attributes and the ancestor chain. The derivation helpers live in the private `css/_states.py`, which reads the same protocol and never imports `dom`; the element namespace check (ADR 0011) moves there too, so both modules share one definition instead of copying it.

5. **`dom` does not implement the hook in this step.** There is no focus, hover, popover or custom element registry model yet, so on `dom` trees every interaction state is false and every derived state comes from attributes. `pseudo_class_state` is not added to `dom.Element` until one of those models exists; the engine treats its absence as normal.

6. **State is read, not tracked.** The state is consulted during matching and is not stored anywhere. Results are cached in the inner-selector memo and in the resolver's `_matched_cache`, so after a state change an embedder needs a new `StyleResolver`, exactly as after a DOM mutation. The protocol docstring of `selectors.py`, `docs/modules/css.md` and this ADR all say so.

7. **One optional property joins the protocol.** `:placeholder-shown` reads a `textarea`'s text through the optional `text_content` property, which `dom` already has. A tree without the property gets the default (not shown).

8. **Alternatives rejected.** One method per state (`is_hovered()` / `is_focused()`): HTML defines more than 30 states, so every host tree would need a wall of stubs, and each new pseudo-class would change the protocol. A state set property (`element.states == {"hover"}`): rejected because derived states are computed lazily per element from attributes and the ancestor chain; a set would force every tree to compute them eagerly, including the ones a stylesheet never asks about.

9. **What stays unsupported.** `:valid`, `:invalid`, `:user-valid`, `:user-invalid`, `:in-range`, `:out-of-range`, `:indeterminate`, `:state()`, `:dir()`, `:lang()`, `:scope`, `:empty`, `:target-within`, `:local-link`, the media states, every other vendor-prefixed pseudo-class and all pseudo-elements still raise `SelectorError`. CSS Conditional 4 makes `@supports selector(...)` true only when every part of the selector is supported, so a pseudo-class that parses but is always false where a browser would match it would make `@supports` lie. Validity needs constraint validation, and `:indeterminate` needs radio button groups and form owners; both are later steps.

## Consequences

- `h1, a:hover { ... }` keeps `h1`, and the six user-agent rules (`dialog:modal`, `[popover]:not(:popover-open):not(dialog[open])`, `dialog:popover-open`, `:any-link:active`, `:focus-visible`, `:autofill`) compile again, so `[popover]` elements without `open` get `display: none`.
- A host that wants live interaction states implements one method instead of 30, and decides per name what it knows. `dom` trees match no interaction pseudo-class until a later step adds a model.
- Computed styles are frozen per resolver with respect to state as well as tree: a hover change needs a new resolver, not just a new match call. This is the same rule the cascade already has for DOM mutations, and it keeps the caches honest.
- The selector engine's specificity, memo and index code treat the new pseudo-classes like any other simple filter, so nothing else in the cascade changes.

## Update

- **CSS step 11f (2026-12):** `:valid`, `:invalid`, `:in-range`, `:out-of-range`, `:user-valid` and `:user-invalid` moved out of item 9's unsupported list into derived states in `css/_states.py`. The `pseudo_class_state` hook is still checked first (`:user-valid` and `:user-invalid` default to `False` without a hook because there is no user interaction yet); without a hook answer, the HTML constraint validation and range rules derive from attributes, value sanitization and owner/fieldset chains (page-supplied `pattern` regexes are not executed and always count as satisfied).
- **CSS step 11f-2 (2026-12):** Follow Chrome 158 for `:in-range` on `number` and temporal candidates with empty sanitized values (matching `:in-range` even without usable `min`/`max`).
