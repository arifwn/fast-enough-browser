# 0031. Events and mutation observers in `dom`

- Status: Accepted
- Date: 2026-12-23

## Context

`ui` (hit testing, input) and later the JavaScript bindings (`webapi`) drive events and mutation observers in the same tree. There is no JavaScript engine and no event loop yet, `dom` may import only the standard library, `utils` and `css.selectors` ([ADR 0003](0003-module-boundaries-and-dependency-direction.md)), and parsing must not get slower for documents that use neither feature.

## Decision

1. **Shapes.** The classes map one to one onto the DOM Standard's interfaces under snake_case names: `EventTarget`, `Event`, `CustomEvent`, `AbortController`, `AbortSignal`, `MutationObserver`, `MutationRecord`. The options dictionaries are keyword arguments; the boolean form of `addEventListener` is the third positional argument, `capture`. DOMException names are Python classes (`InvalidStateError`, `NotSupportedError`, `IndexSizeError`, `AbortError`, all `DOMException`).
2. **Listeners** are callables, or objects with `handle_event(event)`; a callable wins. `obj.method` is a new object at each access, so bound methods are identified by their object and function.
3. **Exceptions in listeners and observer callbacks are reported, not raised.** An `Exception` goes to the thread's reporter (`set_exception_reporter`), which by default logs to the `fastenough.dom` logger, and dispatch or delivery goes on. `BaseException`s such as `KeyboardInterrupt` propagate, and the event is left ready for another dispatch.
4. **The "agent" is the thread.** Pending observers, the microtask flag, the reporter and the two hooks below are thread-local, so documents used from worker threads do not deliver each other's records.
5. **The microtask checkpoint belongs to the host.** When a record (or a transient registration) first needs delivery, the hook set with `set_mutation_microtask_hook` is called with a `notify` function, which the host queues among its other microtasks; a JavaScript engine uses this to order it among promise jobs. Without a hook, a library user calls `document.notify_mutation_observers()`, which runs the DOM's "notify mutation observers" until nothing is pending, as a checkpoint would (a callback that always mutates an observed node therefore loops, as in a browser). A nested call does nothing. Delivery covers the thread, not the one document, because a node has no node document.
6. **Zero cost without observers.** One process-wide set holds the observers that may be registered; every mutation tests it once and takes the old path when it is empty. An observer leaves it on `disconnect()` or when it is collected; one with undelivered records is held by the thread's pending set, so it is not collected before delivery or `disconnect()`. Nothing is allocated per node: the listener state and the registered observer list are two slots that stay unset until first needed (filled with `None` when first read, which is much cheaper to read again), and the parser edits child lists directly, where no observer can exist. Cost: 16 bytes of slots per node. An observer's node list is held weakly, through the registrations the nodes own, so an observer keeps no node alive.
7. **Activation behavior is a hook.** A `click` `MouseEvent` runs the `ActivationBehavior` of the nearest target that has one, with the legacy pre-activation and canceled-activation steps. It comes from the target's `activation_behavior`, or from `set_activation_behavior_provider`, which also reaches detached elements. `ui` implements the elements. `MouseEvent` has no fields yet; `ui` subclasses it.
8. **Trusted events** are made only by `fire_event(target, type, ...)`; `dispatch_event` clears `is_trusted`.
9. **Where browsers and the text of the DOM Standard differ,** a record's `previous_sibling` is read after the inserted node has left its old place, as Chrome does: the text would name the inserted node as its own previous sibling.

## Left for the JavaScript bindings (`webapi`)

Event handler attributes (`onclick`, `onabort`) and inline handlers; the camelCase names and options objects; turning `DOMException` classes into script exceptions; `AbortSignal.timeout()`, which needs the event loop; a `Window` as the parent of `Document`; UTF-16 offsets for character data (this API counts code points); reporting exceptions as `error` events; and running `notify` from the engine's job queue.

## Consequences

- Shadow trees do not exist, so retargeting is the identity function and `composed_path()` is the whole path. Adding shadow trees means revisiting dispatch.
- A signal keeps its dependents (`AbortSignal.any`) alive until it is aborted or collected, where browsers drop those nobody listens to.
- `css` and `renderer` get no mutation hook of their own; they can use an observer.
