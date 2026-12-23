# 0033. Incremental parsing, script hooks and `document.write` in `dom`

- Status: Accepted
- Date: 2026-12-23

## Context

A page driver reads a document from the network in chunks, has to stop the parser where a script runs, and has to accept what `document.write` inserts. There is no JavaScript engine yet, `dom` may import only the standard library, `utils` and `css.selectors` ([ADR 0003](0003-module-boundaries-and-dependency-direction.md)), `dom.parse` must not get slower or change its results, and the host, not `dom`, loads things.

## Decision

### The streaming parser

1. `dom.Parser` has `feed(str)`, `feed_bytes(bytes)`, `close()` and `document`; one parser takes text or bytes, not both. `dom.parse` and `dom.parse_bytes` are the one-chunk cases, built on the same class, with their old loops.
2. The tokenizer suspends at the end of the input instead of reading an end of file, keeping its state. Only three places look ahead (markup declaration open, the keyword after a DOCTYPE name, and named character references); they wait only while what there is can still become what they look for. A CR at the end of a chunk becomes LF at once, and a LF that follows it is dropped when it arrives. The buffered text is handed to the tree builder when the input runs out, so the tree is current after every `feed`.
3. The encoding of bytes is sniffed as `parse_bytes` does: the prescan waits for 1024 bytes or `close()`, a BOM or `transport_encoding` needs only the bytes of a BOM. While the encoding is tentative the bytes are kept, and a `<meta>` that changes it parses them again **into the same `Document` object**, so a driver's listeners stay. Once a script has been prepared for a host, the encoding is final: the host has seen the document, and running it again would run the scripts twice. CPython's ISO-2022-JP incremental decoder raises on some input, so that encoding is decoded at `close()`.

### The scripting flag

4. Scripting is off unless asked for. Passing a `host` turns it on; `scripting=True` alone turns it on without running anything. It changes how `<noscript>` parses (raw text), how it serializes (literally) and how `inner_html` parses into it. `host` with `scripting=False` is an error.

### The script host

5. At each `</script>` of an HTML script the parser runs "prepare the script element": type (classic, module, import map, speculation rules; anything else is not a script and the host is not told), `nomodule`, `event`/`for`, `charset`, and `src` resolved against the document URL (`url=`) and the first `<base href>`. A bad or empty `src`, or a `src` on an import map, fires `error`.
6. `ScriptHost` has two methods. `fetch(script)` starts loading one that needs it (a `src` or a module); the host calls `script.ready(result)` or `script.fail()`, during the call or later. `execute(script)` runs it. `Script` carries the element, `type`, `mode` (`immediate`, `blocking`, `defer`, `async`), `url`, `text`, `result`, `charset` and the attribute flags.
7. An inline classic script runs inside `feed`, at once. A blocking one stops the parser (`parser.blocking_script`); `feed` and `close` return, later input waits, and `ready()` resumes. Deferred scripts run in order after parsing; async ones when ready. The list of scripts that run in order as soon as possible is only for scripts that the parser did not insert, so it is not needed here.
8. An exception from the host is reported as a script error (`set_exception_reporter`) and parsing goes on. `BaseException`, `ProgressCancelled` among them, stops the parser for good, even if the script caught it.

Without a host nothing is prepared at all: no result of preparing a script could be observed.

The parser performs the microtask checkpoint itself (`run_checkpoint`) before preparing a script and after running one, as the standard does at those points, which delivers mutation records without going through the host's microtask hook ([ADR 0031](0031-events-and-mutation-observers.md)). A host with its own microtask queue should drain it before `execute` returns.

### `document.write`

9. `Document.write`/`writeln` insert at the insertion point, which is kept as a stack of input buffers: the input after the point waits and is never copied per script. The text is tokenized before the write returns, unless a script that has to wait holds it back. The script nesting level, the parser pause flag and the ignore-destructive-writes counter follow the standard, so writes from an external script that the parser has passed (`defer`, `async`) and from module scripts do nothing.
10. Where the standard would run `document.open` (a document no parser is running, or between chunks, or from a `DOMContentLoaded` listener), `write` raises `NotSupportedError`. `document.open` and `document.close` are not supported.
11. Writes nested more than 21 deep are ignored, and once one is, all are until the outermost returns. The standard sets no limit; these are Chrome 158's numbers, measured.

### Readiness

12. `Document.ready_state` is `complete` for a document made otherwise. A `Parser`'s document is `loading`, then, at the end of the input, `interactive` with `readystatechange`, the deferred scripts, `DOMContentLoaded`. `complete` is the host's: `parser.finish_loading()`, once everything that delays `load` has loaded, and then the host fires `load` (there is no `Window`). Without a host, the parser completes itself.

### Progress

13. A `Parser` reports one `parse-document` work counted in characters (written ones included, so the count only grows), from its first input to the end of parsing; a restart for another encoding is a second work ([ADR 0020](0020-progress-reports-and-cancellation.md)).

## Consequences and gaps

- A host cannot say that a style sheet blocks scripts, so inline scripts run at once.
- SVG `<script>` elements are not run, and `inner_html` or `parse_fragment` never run scripts.
- Scripts inserted by DOM calls are not prepared; neither is a script that later gets a `src`.
- The tree builder queues no mutation records, so a script's observer does not see the parser's insertions.
- Preparing a script checks that it is connected, which walks to the root: a script costs time in its depth, and the parser sets no depth limit (Chrome caps the tree depth at 512).
- `document.open` and `document.write` after loading need the page driver, which owns navigation.
