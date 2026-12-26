# 0046. Progressive display

- Status: Accepted
- Date: 2026-12-26

## Context

The navigator fetched the document whole, then everything `PageSession.subresources()` named (style sheets, images, icons), and showed the page only when all of it had arrived. One slow image left the window empty. What only a style sheet names (backgrounds, fonts, `@import`) was fetched when the page asked for it while rendering, on the thread that drives the tab.

Measured on Chrome 158 (headless, a local server that delays one resource, a script that reports element rectangles and paint timing):

- The first paint waits for `<link rel=stylesheet>` sheets whose `media` applies and their `@import`s, and for `@import` in `<style>`. A `media=print` or non-matching sheet does not block it, only the `load` event.
- A style sheet in the body blocks the content after it; the content before it is painted.
- A pending `<img>` takes what `width`, `height`, CSS and the attributes' aspect ratio give it, else 0 by 0 (`width=100` alone gives 100 by 0), with its borders and padding. Its `alt` text is not shown.
- Web fonts (`font-display: auto`) hide text for up to 3 s, then show the fallback and swap the font in.

## Decision

### A loader may answer "not yet"

A loader raises `ResourcePending` (`utils.resource`). It is an exception so that no existing loader result changes its meaning. `renderer.Page` draws without the resource, remembers nothing about it as a failure, and `Page.resources_arrived(urls)` asks again. The bytes go through the loader as before, not through the call, so the sandbox needs no second way to carry them: the engine's loader has a `pending` answer, and `resources_arrived` is one more method with URLs as its argument. `docs/modules/renderer.md` says what each kind of resource does while pending and what an arrival redoes.

### The navigator

`Navigator(progressive=True)`, which both shells pass. Its loader never waits: a URL not fetched yet is given to a fetch thread and answered "not yet", so what a style sheet names is fetched like the rest and the tab never waits for the network while it renders. Style sheets and documents have threads of their own, apart from images, so that images that never end cannot hold up the next page.

The page is committed when `PageSession.blocking_resources()` is empty: the navigator waits for what it lists, gives it to the page, and asks again, since an arrived sheet may import another. A sheet anywhere in the document blocks: the document is parsed whole, so Chrome's painting of what comes before a sheet in the body is not possible without incremental parsing.

Events: `page` still means a new page is shown; `changed` asks for it to be drawn again; `loaded` says that everything it named has arrived. Arrivals closer together than 0.3 s are given to the page together, and the last at once. `loading` stays true until `loaded`, and becomes true again when drawing the page names something not fetched yet, so the busy indicator and Stop work as before; `navigating` is true only while another page is on its way. A `<meta>` refresh counts from `loaded`.

Stop ends what is being fetched for the page shown, which then treats those resources as failed. Leaving a page stops its fetches when the next page is shown.

The default is `progressive=False`, which waits as before, for `--dump` and `--screenshot`: headless Chrome's screenshot waits for the `load` event, and their output does not change.

### Fonts do not hide text

A pending web font gives way to the fallback at once and is swapped in when it arrives (`font-display: swap`), whatever the rule says. Chrome's 3 s hidden period needs a timer in the engine, which has none, to shorten a flash on fast connections and lengthen the blank page on slow ones. Every value of `font-display` is still treated alike.

### What stays in place

Scroll position, focus, typed text and find are the page's and survive an arrival. There is no scroll anchoring: when something above the view grows, what is in view moves down by that much. A scroll position from history, or the URL's fragment, is applied again after an arrival while nothing else has scrolled.

## Consequences

- Which sheets block is decided at the page factory's default viewport (1024 by 720), not the window's or terminal's: a sheet whose media applies only at the real size does not hold the first paint.
- The first paint comes after the document and its blocking sheets. When layout costs much more than fetching, as on a long page over a fast connection, it comes only a little earlier, and an arrival that moves things costs another layout, so that the page is complete later than when it waited for everything.
- A page with images that have no sizes is laid out once more for each batch that arrives.
- Loaders given to `Page` by programs keep working unchanged.
- Left for later: incremental parsing and painting, `font-display`, scroll anchoring, `loading=lazy`, and fetching what the preload scanner of a browser would find before the document has arrived.
