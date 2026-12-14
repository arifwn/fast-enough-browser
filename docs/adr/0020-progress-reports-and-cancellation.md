# 0020. Progress reports and cancellation

- Status: Accepted
- Date: 2026-12-13

## Context

Pure Python is slow on large pages, and users accept that as long as they can see what the browser is doing and where the time goes ([modules/ui.md](../modules/ui.md), "Loading progress"). The status bar has to name the current work and its resource while that work runs, and the user should be able to stop it. Library users have the same question without a browser: why does this page take eight seconds?

Today the engine modules are silent until they return. `ui` cannot work around that from outside, because much of the work is nested: style sheets import others, and `renderer.Page` loads `<img>` images while it builds the box tree and background images while it builds the display list. The interface is shared by `dom`, `css`, `renderer` and later `net` and `js`, none of which may import `ui` ([ADR 0003](0003-module-boundaries-and-dependency-direction.md)).

## Decision

### One optional callback

The slow entry points take a keyword-only `progress=None`, a callable that receives a `ProgressEvent`: `dom.parse`, `dom.parse_bytes`, `css.document_stylesheets`, `css.parse_stylesheet` and `renderer.Page`, then their `net` and `js` counterparts. It is passed in explicitly, like `loader=` and `image_decoders=`. There is no global hook. The types live in `fastenough.utils.progress`.

```python
@dataclass(frozen=True, slots=True)
class ProgressEvent:
    phase: str  # "start", "step" or "end"
    work: str  # what is done, see the table
    id: int  # the same for all events of one piece of work
    parent: int | None  # id of the work it is nested in
    resource: str | None  # URL; None for inline content or without a URL
    done: int | None  # units finished, in "step" events
    total: int | None  # units in all, None when not known
    elapsed: float  # seconds since the start of this work
    error: Exception | None  # in "end" events: why it failed
```

| `work` | Reported by | `resource` | Unit of the steps |
| --- | --- | --- | --- |
| `fetch` | the caller of the loader, later `net` | the URL | bytes, only with `net` |
| `parse-document` | `dom` | `None`; the code that knows the page's URL fills it in | characters |
| `parse-stylesheet` | `css` | the sheet, `None` for `<style>` | rules |
| `decode-image` | `renderer` | the image | rows or blocks |
| `style` | `renderer` | the page | elements |
| `layout` | `renderer` | the page | block boxes, each counted once; no total |
| `paint` | `renderer` | the page | display list: boxes; raster: commands |
| `script` | `js` | the script, `None` when inline | none |

- `start` is sent before the work, so the slow item is named while it runs.
- Every `start` gets one `end`, also when the work fails, unless the callback itself raised. A failure that the engine turns into data (a broken image, a missing style sheet) is in `error`, and stays in `image_errors` or `load_error` as before.
- Cached results send nothing, because nothing is done.
- `style` covers computing styles and building boxes. The two are interleaved, and separating them would cost more than it tells.
- New kinds of work may be added, so a callback must ignore names it does not know.

### Steps inside long work

Long work reports how far it is, at most about ten times a second per piece of work. The loops count units and look at the clock only every so many units, so the limit does not depend on the callback.

`done` never goes down and never exceeds `total`. Flex, grid and table layout can lay out a box several times, so `layout` counts each box once, and a step may repeat the previous `done`. A step says "still working here"; it does not predict the time left.

`DecodeRequest` gains an optional `progress(done, total)` function. The built-in decoders call it. A user-supplied decoder may, and one that ignores it still works.

### Cancelling

A callback stops the work by raising `ProgressCancelled`. It derives from `BaseException`, as `asyncio.CancelledError` does, so the handlers that turn a failed load or a broken image into data cannot swallow it. It leaves through the call that was running.

- After a cancel no more events are sent for that call, not even the open `end`s.
- Finished work stays cached, unfinished work is dropped. Calling the same `Page` method again is allowed, and continues from what was finished.
- Work stops at the next report, not at once. Inside a loader or a native decoder that does not report there is nothing to stop. `net` will need its own timeouts and cancellation.

Any other exception from the callback is a bug in the caller's code and must not be hidden. It propagates too, and is never recorded as a broken image or a failed load. If a decoder catches it, the engine raises it again at that decoder's `end`.

### Rules settled while building it (step 6c-3b)

- `end` is sent when work fails with an `Exception`, innermost first, and the exception goes on unchanged. No `end` follows a callback that raised, nor an exception that is not an `Exception` (`ProgressCancelled` from a loader or a decoder, `KeyboardInterrupt`, `GeneratorExit`).
- An exception of the callback is raised again when the code it went through caught it: a decoder that swallows it or wraps it does not get to keep it.
- `dom` does not know the page's URL, so `parse-document` has `resource=None`. A caller can fill it in with `dataclasses.replace` before passing the event on, as `tools/render.py` does.
- `dom.parse_bytes` reports the second parse after a `<meta>` changes the encoding as a second `parse-document`; the first ends without an error. Its `total` is known only once the bytes are decoded, so the `start` of `parse_bytes` work has none.
- A `fetch` ends with an error when the loader raises, returns `None` or returns the wrong type. For an `@import` whose loader returns `None`, `ImportRule.load_error` stays `None` as before, so the event is the only place that says it.
- The work of an imported style sheet, and the `fetch` of the import, are nested in the importing sheet's work. `parse-stylesheet` counts rules at every depth and has no total.
- A raster target with its own `draw()` gets `paint` start and end without steps.
- `done` and `total` of a decoder's `progress(done, total)` are checked: they are made integers, `done` never goes down, the first `total` stays, and calls after the decoder returned are ignored. The built-in PNG decoder counts rows twice over (unfiltering and conversion); JPEG and GIF have no total.

### Threads

The callback runs synchronously on the thread that does the work, so it should be quick. Passing the event to a window's thread is the caller's job, and events are immutable to make that safe. A shell sets a flag when the user presses Stop, and its callback raises when it sees the flag.

Ids are unique in the process. Work that runs at the same time (parallel fetches in `net`) sends interleaved events, told apart by `id` and `parent`. Whether the engine runs in a thread or in a process stays open in [modules/ui.md](../modules/ui.md): events are plain data and can cross both, except that an `error` may not pickle.

### Keeping the timings

`utils.progress.ProgressLog` is a ready-made callback that keeps the finished work. `slowest(count)` lists it by own time, which is `elapsed` without the time of nested work, so a slow image is not also blamed on the layout that loaded it. It can forward each event to another callback, so a status bar and the log work together. `tools/render.py --progress` prints live progress to standard error and the slowest items at the end. The browser shows the same list later.

### Cost

Without a callback, each piece of work pays one `is not None` check, and the inner loops either the same check or a counter. `tools/bench_parse.py`, `tools/bench_css.py`, `tools/bench_cascade.py` and `tools/bench_render.py` must stay within noise without a callback, and within 2% with one that does nothing. A loop that cannot meet this reports no steps, and the documentation says so.

## Consequences

- The status bar, the Stop button and the list of slow items all rest on one interface, which can be used and tested before any shell exists.
- The names in the table, the event's fields and the cancelling rules become public API. Fields can be added with defaults.
- Every module that adds slow work (SVG, TrueType, scripts) has to report it. Module docs and agent prompts should ask for that.
- A cancel can leave any instrumented function at a report, so those functions must not leave shared state half changed. Tests cancel at every report of a page and compare a second run with an uninterrupted one.
- Events hold the resource's full URL, which can be a `data:` URL of megabytes. Whoever displays it must shorten it.

## Alternatives considered

- **The `logging` module.** It is global, so two pages in one process mix, and it has no nesting, timings or way to stop.
- **A cancel token next to the callback.** It would allow stopping without listening, but it is a second parameter on every entry point, checked in the same places.
- **Entry points as generators that yield progress.** Every caller would have to drive them, and nested loaders and decoders could not report through them.
- **Returning `False` from the callback to cancel.** A callback that forgets to return would look the same as one that returns `None`, and every loop would have to unwind by hand.
