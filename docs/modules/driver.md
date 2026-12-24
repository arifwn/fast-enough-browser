# `fastenough.driver`

## Purpose

What every front end needs between "here is a URL" and "here is a frame"
([ADR 0043](../adr/0043-page-driver-and-front-ends.md)). It has two halves that
will live in different processes and do not import each other's dependencies
(checked by `tests/test_dependencies.py`).

| Module | Runs in | Imports |
| --- | --- | --- |
| `driver.page` | the engine process (today: the same process) | `utils`, `css`, `dom`, `renderer` |
| `driver.navigator` | the browser process | `utils`, `net` |
| `driver.pages` | the same process | `driver.page` |

`driver/__init__.py` imports nothing until a name is asked for, so importing the
navigator does not load the engine. `driver` needs no `ui`, so other projects can
render pages headlessly.

## The page: `driver.page.PageSession`

Made from a response: URL, status, headers, body chunks, and a loader for
subresources. HTML is parsed with `dom.Parser` with scripting off, other text is
shown as plain text, an image as a page holding it. The `renderer.Page` is made
on the first frame, the loader is asked once per URL (failures are remembered),
so a rebuild fetches nothing.

Every argument and result is plain data: numbers, strings, lists, dictionaries
and bytes. A test sends every public method's result through `json.dumps`.

**Frames.**

- `frame_pixels(width, height, scroll_x, scroll_y, scale, full_page=)` gives
  RGBA bytes with their size, scale, the clamped scroll position and the content
  size.
- `frame_cells(columns, rows, scroll_row, ascii=, images=, overflow=, graphics=)`
  gives rows of `[char, fg, bg, flags, link]` cells, the link table, the scroll
  row and the total rows, and with `graphics` the images (RGBA) and where each
  one goes. `renderer.TextGrid.from_data` rebuilds a grid from it, so the other
  side writes text, ANSI, the reference list and images with the renderer's own
  helpers. The engine sends no escape sequences.

**Input.** `scroll_to`, `scroll_by`, `pointer_down`/`up`/`move` (page CSS
pixels, or grid columns and rows with `cells=True`), `key`, `text`,
`focus_next`, `focus_previous`, `activate`, `choose` (a `<select>` option),
`find`, `find_next`. Each returns a *reaction*: `changed` (draw a new frame),
`navigate` (a request), `handled`, `hover_link`, `cursor`, `options`, `message`,
`scroll_x`, `scroll_y`, `scroll_row`, `focus` (`tag`, `type`, `link`, `value`,
`caret`), `matches` and `match`. `info()`, `subresources()` and `refresh()`
describe the document.

**The page never navigates.** A link, a form submission and
`<meta http-equiv=refresh>` give a request: `method`, `url`, `body`,
`content_type`, `referrer`. A link to a fragment of the same document scrolls and
sets `:target` instead.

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

**Rebuilding.** A change of control state, typing included, `:target` or
`<details open>` makes a new `renderer.Page` for the next frame (several key
presses before a frame cost one rebuild). Painting one rectangle and keeping
parsed sheets and decoded images across a rebuild are later work, so typing on a
large page is slow.

## Gaps

- The caret position is given as an index; nothing draws a text cursor.
- A click in a text field puts the caret at its end.
- The content of a closed `<details>` other than elements (bare text) still
  shows, and iframes are not shown as links.
- `position: fixed` boxes scroll with the page.
- File inputs choose nothing, and `<input type=color>` and ranges have no
  editing keys.
