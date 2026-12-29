# `fastenough.driver`

See also the [implementation notes](driver-notes.md) of each finished step.

## Purpose

What every front end needs between "here is a URL" and "here is a frame"
([ADR 0043](../adr/0043-page-driver-and-front-ends.md)). It has two halves that
will live in different processes and do not import each other's dependencies
(checked by `tests/test_dependencies.py`).

| Module | Runs in | Imports |
| --- | --- | --- |
| `driver.page` | the engine process (today: the same process) | `utils`, `css`, `dom`, `renderer` |
| `driver.navigator` | the browser process | `utils`, `net` |
| `driver.downloads` | the browser process | `utils`, `net` |
| `driver.pages` | the same process | `driver.page` |

`driver/__init__.py` imports nothing until a name is asked for, so importing the
navigator does not load the engine. `driver` needs no `ui`, so other projects can
render pages headlessly.

## The page: `driver.page.PageSession`

Made from a response: URL, status, headers, body chunks, and a loader for
subresources. HTML is parsed with `dom.Parser` with scripting off, other text is
shown as plain text, an image as a page holding it. The `renderer.Page` is made
on the first frame, the loader is asked once per URL (failures are remembered),
so a rebuild fetches nothing. A loader that raises `ResourcePending` is asked
again only after `resources_arrived(urls)`.

**Resources that arrive later.** `blocking_resources()` lists the style sheets
the first paint waits for; it builds the `renderer.Page`, which asks the loader
for them. `resources_arrived(urls)` returns `{"changed": bool}`
(`renderer.Page.resources_arrived`; docs/modules/renderer.md). Scroll position,
focus, typed text and find survive. A scroll position from history or a
fragment is applied again after a change while nothing else has scrolled, and
`scroll_position()` keeps giving the history position until the page is tall
enough. A change of viewport size now keeps the page's style sheets
(`Page.set_viewport`).

Every argument and result is plain data: numbers, strings, lists, dictionaries
and bytes. A test sends every public method's result through `json.dumps`.

**Color scheme.** `color_scheme` (`"light"`, the default, or `"dark"`) is the
user's preference (`renderer.Page(color_scheme=)`), also used to choose the
resources `subresources()` lists. `set_color_scheme(scheme)` changes it without
loading again, as a browser does when the system switches: the `renderer.Page`
is rebuilt from the same document on the next frame, so typed text, focus and
scroll stay, and only resources not loaded before are asked for. Its reaction
has `changed`. `InProcessPages` and `sandbox.SandboxPages` take `color_scheme=`
and keep it in an attribute of that name, for the pages made from then on.

**Frames.**

- `frame_pixels(width, height, scroll_x, scroll_y, scale, full_page=, base=)`
  gives RGBA bytes with their size, scale, the clamped scroll position, the
  content size and the frame's `id`. The frame shows the position to the nearest
  device pixel. A scroll moves the last frame's pixels and paints the uncovered
  strip; with `base` set to the `id` of the frame the caller holds, only the
  painted `rects` are sent, with `moved`, for `utils.frames.apply_moved`
  ([ADR 0045](../adr/0045-scrolling.md)). Fixed and sticky boxes and fixed
  backgrounds are painted again after a move, and hit testing, find, the caret
  and the selection use where they are drawn
  ([ADR 0050](../adr/0050-fixed-and-sticky-while-scrolling.md)). With
  `scrollbar=` (a width in CSS pixels) `width` and `height` are the caller's
  whole view: the page is laid out and drawn beside the scroll bars it needs,
  media queries and viewport units still seeing the whole view, and `bars` says
  what each takes. `canvas` is the colour behind everything and `fixed` the
  rectangles that stay in the view as the page scrolls on, so that a shell can
  show a scroll before the frame for it
  ([ADR 0051](../adr/0051-input-first-scrolling.md)). `margins=[above, below,
  sides]` asks for more of the page than the view, `view` then saying where the
  view lies; a frame painted whole is only the view unless `extend`, which
  grows the last frame (`from`).
- `frame_cells(columns, rows, scroll_row, ascii=, images=, overflow=, graphics=)`
  gives rows of `[char, fg, bg, flags, link]` cells, the page's `canvas` colour
  (`None` is white), the link table, the scroll
  row and the total rows, and with `graphics` the images (RGBA) and where each
  one goes. `renderer.TextGrid.from_data` rebuilds a grid from it, so the other
  side writes text, ANSI, the reference list and images with the renderer's own
  helpers. The engine sends no escape sequences.

**Input.** `scroll_to`, `scroll_by`, `pointer_down`/`up`/`move` (page CSS
pixels, or grid columns and rows with `cells=True`), `key`, `text`,
`clear_field` (empty the focused field), `delete_selection`, `select_all`,
`clear_selection`, `focus_next`, `focus_previous`, `activate`, `choose` (a `<select>` option),
`find`, `find_next`. Each returns a *reaction*: `changed` (draw a new frame),
`navigate` (a request), `handled`, `hover_link`, `cursor`, `options`, `message`,
`scroll_x`, `scroll_y`, `scroll_row`, `focus` (`tag`, `type`, `link`, `value`,
`caret`), `matches` and `match`. A link that downloads (below) adds its
`download` value: `hover_download` in the reaction of the pointer, `download`
in `focus`. `info()`, `subresources()` and `refresh()`
describe the document.

**Changing a document from outside.** `update_elements(changes)` is for a front
end's own document, such as the window shell's controls. Each change is
`(id, name, value)`: `#text` sets the text, `#value` a field's value (caret at
the end), `#focus` and `#blur` move the focus, and any other name sets or, with
`None`, removes an attribute. Nothing is parsed as markup, and an unknown id is
skipped. It returns a reaction; with no changes it just reports the focus.

**Selection** ([ADR 0047](../adr/0047-text-selection.md)). The page keeps one
selection, an anchor and a focus, each a text node and an offset. A press and
drag (`pointer_down`, `pointer_move`, `pointer_up`) selects characters,
`pointer_down(count=2)` a word, `count=3` a block, and `shift=True` extends to
the point; the caller decides what is a double click. In cells a drag takes the
cells at both ends and a press that stays in its cell selects nothing.
`select_all()`, `clear_selection()` and `selected_text()` (Chrome's
`Selection.toString()`, at most 4 Mi characters) are the other calls, and every
reaction says `selection`. A drag from a link selects its text instead of
following it; a press that moves less than 4 px still follows it. Buttons,
fields and lists leave the page's selection alone, a field that takes the focus
ends it, and typing, find, scrolling, a color scheme and `Escape` keep it.
Pixel frames draw it over the page in the `::selection` colors (Chrome's
`#3367d1` and white by default), cell frames in reverse video; only what is in
the frame is drawn. On a page of 1500 paragraphs, all selected: the first
selection builds the hit index and text map (0.6 s, once per layout), a pointer
move takes under 1 ms, `selected_text()` 150 ms, and a pixel frame 68 ms
against 37 ms without a selection.

**Selection in fields.** A text field has a caret and, at most, the other end
of a selection. `key(shift=True)` with the arrows, `Home` and `End` extends it,
`word=True` (Ctrl) goes by words (and `Home`/`End` to the ends of the value;
`Backspace`/`Delete` remove a word), an arrow without `shift` goes to that end
of the selection. A click puts the caret, a drag selects, a double click takes a
word (all of a password), a triple click the value or a textarea's line, and
`shift` extends. `text()` replaces the selection (`maxlength` counts what is
left), `Backspace`, `Delete` and `delete_selection()` (cut) remove it,
`select_all()` with a field focused takes the value, and `selected_text()` gives
it, but never a password's. Leaving the field ends its selection. A frame draws
it like the page's; in cells the focused field is reversed already, so the
selected cells are the ones that are not.

**Context menu** ([ADR 0048](../adr/0048-the-context-menu.md)).
`context_at(x, y, cells=)` says what a menu offers at a point, or, with no
point, at the focused element: `x`, `y` (the point, or under the element, in page
CSS pixels), `url` and `frame_url` (the document's), `link` (`url`, `scheme`,
`text`, `download`), `image` (`url`, `scheme`, `alt`; `<img>` only, not CSS
backgrounds), `on_selection`, `selected` (a length), `field` (`cut`, `copy`,
`paste`, `select_all`) and `reaction`. A text field there takes the focus and,
outside its selection, the caret; a point beside a focused text field takes
the focus from it. Nothing is followed, and the page's selection stays unless a
text field takes the focus (which ends it, as for a click). A URL over 64 Ki characters is `None`; `context_url("link"|"image")`
gives the whole of the last one. The front end must judge every URL itself
(`Navigator.refusal`). No part of a password is in the answer.

**The page never navigates.** A link, a form submission and
`<meta http-equiv=refresh>` give a request: `method`, `url`, `body`,
`content_type`, `referrer`, `target`, and `download` for a link with the
`download` attribute (below). `target` names the browsing context a link
opens in, `None` for this one: the `target` attribute of the `a` or `area`, or
else of `<base target>`, cut at 256 characters, where empty, `_self`, `_top` and
`_parent` (ASCII case-insensitive) are `None`. A front end with tabs opens a new
one for any other name (names are not remembered, so the same name opens another
tab each time). Forms and refreshes always have `None`: a form with a `target`
submits in its own page. A link with a target gives a request even for a
fragment of this document. A link without one to a fragment of the same document
scrolls and sets `:target` instead; `info()["left"]` then holds the scroll position it left,
for history. `scroll_position()`, `restore_scroll()` and `go_to(url)` are what
history needs to move around a document that is already loaded.

**Keys.** `Tab` (with `shift`) moves focus in tab order (positive `tabindex`
first). In a text field: typing, Backspace, Delete, Left, Right, Home, End, Up
and Down in a `<textarea>`; Enter submits implicitly (a new line in a
`<textarea>`). Space and Enter press buttons; Space toggles check boxes and
radio buttons, the arrows move within a radio group; the arrows change a
`<select>`, Space and Enter offer its options. Constraint validation blocks a
submission unless `novalidate` or `formnovalidate` says otherwise.

**State.** Control state lives on the `dom` elements (`dom.forms`). The page
holds the scroll position, the focused element, the carets and the find state.
Focus is drawn as a ring over the page: author `:focus` styles are not applied,
so `:focus` is cleared while the page is styled. `:target` styles are applied.

**Typing and the caret.** A text field's size does not depend on its value, so
typing lays out that field's content again and nothing else
(`Page.edit_control`, `backends.text.edit_grid_control`). A frame of cells has
`caret`, `[row, column]` or `None`; a frame of pixels has `caret`,
`[x, y, width, height]` or `None`, and `damage`, `None` when all of the frame may have
changed (also after a scroll) or the rectangles that changed since the last one. Long values scroll in their
field, and a focused field scrolls into view when typed into. On the English
Wikipedia article on Python one typed character takes 6 to 9 ms in cells
(150 by 45) and 24 ms in pixels (1200 by 800), where a rebuild took 4.7 s.

**Rebuilding.** Any other change of control state, `:target` or
`<details open>` makes a new `renderer.Page` for the next frame (several key
presses before a frame cost one rebuild). Keeping parsed sheets and decoded
images across a rebuild is later work.

**Animated images.** `advance_animations(elapsed_ms)` is how time reaches the page; the caller owns the clock. It returns `changed`, `next_ms` (when the next frame of an image in the view of the last frame is due, `None` when nothing there animates) and only what changed in that view: for a pixel frame `patches` (`x`, `y`, `width`, `height` in frame pixels and `rgba`), for a cell frame the changed runs of cells (`rows`, placed by `segments`) and, with `graphics`, the changed `images` of the frame by index. No frame call is needed after it; `frame_pixels` and `frame_cells` draw the current frames. An image starts when a frame first shows it. One out of view is only counted on: not decoded, not drawn, not in `next_ms`. The session owns the `renderer.Animations`, so a rebuilt page goes on where it was. On a saved Wikipedia article (1 MB of HTML, 1400 rows of 160 columns) with a 100x100 GIF, a step in an engine process takes 6 ms in cells and 1.2 ms in pixels (1280x800), against 10 ms and 40 ms for drawing the view again after a scroll; the first step, which decodes the frames, takes 62 and 24 ms.

## The navigator: `driver.navigator.Navigator`

`Navigator(session, page_factory, check=None, downloads=None, save=True,
manager=None, workers=6, progressive=False)` turns requests into pages. The session is a `net.Session`, which
follows redirects and keeps cookies and the cache.
`driver.InProcessPages(**options)` is the factory that makes `PageSession`s
here; a later one runs them in engine processes, and the navigator cannot tell
the difference.

**The loop.** Fetches run on a thread pool. Register `fileno()` with a
`selectors` loop for reading, and call `handle()` when it is readable or when
`timeout()` seconds have passed. `load`, `back`, `forward`, `reload`, `stop` and
`handle` return events: `progress` (`url`, `done`, `total`), `page` (`url`,
`status`, `error`: `navigator.page` is new or has moved), `download_started`
(`url`, `id`, `name`; `download` with `url` and `path` without a manager),
`stopped`, `refused` and `failed` (`url`, `message`), and from a progressive
navigator `changed` and `loaded` (below).
`history()` gives the entries with their scroll positions, `note_url()` records
a fragment the page followed itself, and `close()` joins the threads.

**Progressive loading** (`progressive=True`, [ADR 0046](../adr/0046-progressive-display.md); the shells use it).
The document is fetched, then everything `subresources()` names, style sheets
on the same threads as documents and the rest on threads of their own. The
page is shown (`page`) when `blocking_resources()` is empty: linked sheets
whose `media` applies and every `@import` have arrived or failed. The loader
never waits: what is not fetched yet, also what only a style sheet names, is
put on a thread and answered with `ResourcePending`, and when it is done the
page is told with `resources_arrived(urls)`. Arrivals closer than 0.3 s
(`_REDRAW_INTERVAL`) are given together, the last at once; `changed` follows
if the page may look different. `loaded` says nothing is outstanding. The
first check comes one turn of the loop after `page`, so that the front end has
drawn once and asked for what the style sheets name. A front end that draws
later (the window, or a hidden tab) may get `loaded` first: whatever the page
shown names after that (a background, a font, an image for a new size) makes
`loading` true again, with `progress`, `changed` and another `loaded`, unless
the user pressed Stop.

`loading` is true until `loaded`; `navigating` only while another page is on
its way. `stop()` ends the fetches of the page shown, which takes them as
failed. A `<meta>` refresh counts from `loaded`.

**Loading without `progressive`** (`--dump`, `--screenshot`). The document is fetched first. What `page.subresources()` names is
then fetched in parallel, and the page is shown when all of it has arrived. The
page's loader is answered from those results, waiting on the fetch itself and
never on the wake-up pipe, so asking from the loop's thread cannot deadlock.
What only a style sheet names (backgrounds, fonts, imports) is fetched when the
page asks, on the loop's thread.

**Responses.** HTML, `text/plain`, `image/*` and responses without a type are
shown. Anything else, and `Content-Disposition: attachment`, is a download. The
document is fetched with `Session.open`, so this is decided from the headers,
before the body. With `manager=` (a `Downloads`, below) the open response is
handed to it, nothing is asked twice, the tab is free at once and the event is
`download_started`. Without a manager the body is read whole, under
`max_body`, and saved to `downloads` (else `XDG_DOWNLOAD_DIR` from
`user-dirs.dirs`, else `~/Downloads`). With `save=False` (`--dump`) it is a
`failed` event, and so is, without a manager, an error status (400 and up):
its body is not the file.
A network error, or an HTTP error status without a body, becomes an error page.

**`<a download>`.** A link with the attribute gives a request with `download`
(the attribute's value, maybe empty, cut at 255 characters) if it goes to a
`data:` URL or to the document's own scheme, host and port; a `target` is then
ignored. The navigator saves the response whatever its type, unless redirects
ended at another origin, which is an ordinary navigation. `file:` documents
have no origin, so the attribute does nothing there.

A front end that opens a link itself (in a background tab) asks the page
whether it downloads instead: `hover_download` and `focus["download"]` follow
the same rule as a click. If present, it loads a request with `download` and
no `target` in the same tab's navigator, and no tab opens, as in Chrome 158.

**Downloads the user did not ask for.** `load(target)`, `back`, `forward` and
`reload` are the user's doing: the shells call `load` for typed addresses and
for the requests a page returns from a click or a key. A `<meta>` refresh, and
`load(..., user=False)`, are not. A tab may start 3 downloads
(`MAX_AUTOMATIC_DOWNLOADS`) of the second kind in a row; the next is a `failed`
event, and anything the user does resets the count. Without scripts a page has
only the refresh, once per committed page, so the limit is a backstop for now.
An HTTP redirect is part of the navigation that the user started.

## Downloads: `driver.downloads.Downloads`

`Downloads(session, directory=None, max_active=4, state=None)` is shared by every tab
([ADR 0044](../adr/0044-downloads.md)). It has the navigator's loop interface
(`fileno()`, `handle()`, `timeout()`, `close()`) and these commands:

- `start(url, referrer=None, filename=None, stream=None, method="GET")`
  returns an id. `stream` is an open `net.ResponseStream`, else it fetches.
- `cancel(id)` stops and deletes the partial file, also of a paused one.
- `pause(id)` stops a running or queued `GET`, drops its connection and keeps the
  partial file. `resume(id)` asks for the rest; without a validator, or when the
  server answers `200`, it starts over.
- `retry(id)` tries a failed or cancelled `GET` again, with a `Range` request if
  the partial file is there and the server gave a validator.
- `save(url, name, write, folder=False)` saves a page ([below](#saving-a-page-driversave)).
- `remove(id)` takes one off the list and deletes a partial file; a complete file
  stays.
- `list()` gives every download as plain data: `id`, `url`, `name`, `path`,
  `state` (`queued`, `in_progress`, `paused`, `done`, `failed`, `cancelled`),
  `received`, `total` (or `None`), `speed` (bytes a second), `error`,
  `resumable` (unfinished, and would go on rather than start over) and
  `deleted` (finished, and the file was gone when the list was loaded).
  `active` counts the queued and running ones.
- `persistent` says whether the list is saved; `warning` what went wrong with
  the state file.

`handle()` returns `download_started`, `download_progress` (at most four a
second for each), `download_paused`, `download_done`, `download_failed` and `download_cancelled`,
each with those fields.

**Files.** A download is written to `NAME.part` and linked to `NAME` when
complete, so no existing file is replaced, not even one made meanwhile; a taken
name becomes `NAME (1)`, `archive (1).tar.gz`. The name comes from
`Content-Disposition` (`filename*` first), else the `download` attribute, else
the URL, without path separators, control characters or leading dots, at most
200 bytes. Files are made with mode `0666` less the umask: never executable. An
error status (400 and up) fails the download, as in browsers, also for a
response the navigator handed over: its body is the server's error page.

**The saved list.** With `state=` (the shells pass `download_state_file()`,
`$XDG_STATE_HOME/fastenough/downloads.json`) the list is loaded at the start and
saved after each change of state, as
[ADR 0044](../adr/0044-downloads.md#the-list-is-kept) says: at most 100
entries, mode `0600`, one browser at a time (`flock`), a damaged file set aside
as `.bad`. `close()` keeps what is resumable as `paused`; nothing starts by
itself. A finished file is not marked with where it came from, as in Chrome.

**Gaps.** A queued download that a navigator opened holds its connection until
its turn. Nothing checks a downloaded file. A name lookup that is left behind
keeps its thread until the system gives up. On Windows nothing stops two
browsers from writing one list, and it is untried there.

**Decisions.**

- A submitted form is not sent again: Back, Forward and Reload of a `POST`
  result use the stored response. A redirected `POST` is a `GET` entry.
- A refresh of at most one second, or to the same document, replaces the history
  entry; a later one adds one. An error page's refresh is not followed.
- Stop during the document leaves the current page. Stop during the subresources
  shows the new page with what arrived.
- `check(url)` may refuse a URL by returning why. It is asked for every
  navigation, refresh and subresource, but not for the targets of HTTP
  redirects, which `net` follows itself (and never to a local file).
- Only a local file may send the browser to a local file. A request dictionary
  and a refresh come from the page: from any other document they may reach
  `http:`, `https:`, `data:` and `about:` only. A URL given as a string is the
  user's own choice. When another navigator loads a page's request (a link
  opened in a new tab), `load(request, opener=url)` takes the `shown_url` of the
  navigator that shows the page, and the rule is applied to it; without an
  opener a navigator that shows nothing refuses.

## Saving a page: `driver.save`

[ADR 0049](../adr/0049-saving-a-page.md). `Navigator.page_source()` gives what
was received for the page shown (`PageSource`: URL, type, title, bytes, the
navigator's `check` and loader, and the resources it already has) or raises
`SaveError` (no page, an error page, `about:`).

- `save.save_html(downloads, source)` writes the bytes as they came.
- `save.save_complete(downloads, source, page)` writes `NAME.html` and
  `NAME_files/`, where `page` is `PageSession.describe_for_saving()`: each file's
  `text` and `refs` of `[offset, resource, html, fragment]`, and `resources` of
  `url`, `kind` (`file` or `sheet`) and `file` (a sheet's text). It trusts none
  of the URLs: they are fetched as the page may load them.

Both go through `Downloads.save(url, name, write, folder=)`: the entry has
`page` true and `missing` (files left as links), can be cancelled, and is never
paused, resumed or retried. `save.page_filename()` gives Chrome's default name.

## `fastenough --dump` and `fastenough --screenshot`

`ui.dump` drives the navigator for one page and writes it (see
[ui.md](ui.md)). It uses `sandbox.SandboxPages`, the sandboxed page factory,
where the lock is sufficient, and otherwise refuses everything but `about:`
unless `--no-sandbox` is given (ADR 0043).

## `SandboxPages`

`sandbox.SandboxPages` is a page factory with the same call as
`InProcessPages`; its pages have the methods of `PageSession`, run in a locked
engine process each, and have `close()`. Its `color_scheme=` (and attribute)
goes to every new page in the `open` message, and `set_color_scheme` is one of
the methods. The method table they are generated from
(`sandbox/_api.py`) is shared with the engine host, and a test fails when a
public `PageSession` method is missing from it. The navigator closes a page when
it is replaced, discarded or the navigator closes, and a page whose engine is
gone becomes a `failed` event; going back or loading again starts a new engine.

Each call is synchronous for the caller: while it waits it answers the engine's
fetch and font requests and passes progress events to the factory's
`progress=` callback, which may raise `ProgressCancelled` to stop the call. A
front end with a status bar and a Stop key works that way until the navigator
drives `sandbox.EngineProcess` asynchronously, which is later work.

## Gaps

- Find, hit testing and `:placeholder-shown` or `:valid` styles do not see
  typed text until something else rebuilds the page. In a transformed field a
  pixel frame is repainted whole and the caret ignores the transform.
- A click in a text field puts the caret at its end.
- The content of a closed `<details>` other than elements (bare text) still
  shows, and iframes are not shown as links.
- A sticky box inside an `overflow: scroll` box does not move (there is no
  inner scrolling).
- File inputs choose nothing, and `<input type=color>` and ranges have no
  editing keys.
- `:checked` of a control without recorded state is still its attribute, so
  several `checked` radio buttons of a group all match until one is pressed.
- A half-typed number is an empty value, not `badInput`.
- `javascript:` links say that JavaScript is not supported; `mailto:` links and
  form actions go nowhere.
- The navigator calls pages synchronously, so it does not yet run engine
  processes from its loop (`EngineProcess` has the interface for it).
- A refresh to another fragment of the same page loads it again.
- `.ico` images are not decoded.
