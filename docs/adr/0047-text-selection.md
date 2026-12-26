# 0047. Text selection

- Status: Accepted
- Date: 2026-12-26

## Context

Neither shell could select or copy a part of a page or of a field. The page driver (ADR 0043) holds the document and the layout, and the shells hold the pointer, the keys and the clipboard, in another process.

## Decision

### The engine holds the selection

`driver.PageSession` keeps one selection: an anchor and a focus, each a text node and an offset in its data, or a range of the focused field's value. Positions are DOM positions, so a layout rebuilt for a new color scheme or width keeps them; a text node that leaves the document drops the selection. A new document is a new session, so navigation clears it. Typing, find, scrolling and `Escape` keep it, as in Chrome 158.

`pointer_down(count=, shift=)` begins or extends it, `pointer_move` moves the focus while the button is held, and `pointer_up` ends the drag. The page reads no clock: the shell says what is a double or triple click. `select_all()`, `clear_selection()` and `selected_text()` are the rest of the interface, and every reaction says `selection`.

### Words, paragraphs and text are what Chrome does

`renderer.selection.TextMap` is built over the hit index, so what can be selected is what was painted: collapsed white space is one space, `display: none` and `visibility: hidden` text is not there, nor is `user-select: none` text, generated content or the content of controls. Positions are ordered as in the document, not as laid out. `selected_text()` gives what Chrome's `Selection.toString()` gives, measured with headless Chrome 158: a new line between blocks, two after a `<p>`, one for each `<br>`, a tab between table cells. A double click takes a word (`utils.words`), a triple click the lines of one block between forced breaks with the new lines that end it; dragging or Shift+clicking afterwards adds whole words or blocks.

A press on a link followed by a drag selects its text. Chrome starts a drag and drop of the link instead, which we do not have. A press that moves less than 4 px (or stays in one cell) is still a click. A press on a button, field or list leaves the page's selection alone.

### Fields

A field has its caret and an anchor, as indexes in the value. Shift with the moving keys and `key(word=True)` (Ctrl) behave as in Chrome on Linux; typing and pasting replace the selection and cut removes it. A password's text is never given out, here rather than only in the shells. Unlike Chrome, focusing a field with `Tab` puts the caret at the end instead of selecting all, and leaving a field forgets its selection. The mapping from a point to an index, and the rectangles of a range, come from the field's laid-out lines (`Page.field_index_at`, `field_rects`).

### Shells

A click count and Shift go with `pointer_down`; a release anywhere ends a drag. Copying takes the selection when there is one (no-break spaces as spaces) and otherwise does what it did before: in the window Ctrl+C, Ctrl+X and Ctrl+Shift+C, in the terminal `y` and Ctrl+Y, so `y` copies what is highlighted and `Y` still means the address. The terminal keeps Ctrl+C for stop, and leaves Shift+drag to the terminal. The primary selection, drag and drop and scrolling while dragging past an edge are not done.

### Drawing

In pixel frames the highlight is an overlay: the background is filled over the page and the text of the display list is drawn again on it, clipped to the highlight. The colours are Chrome's (`#3367d1` and white), or those of an authored `::selection` rule. In cell frames the selected cells are reversed; the focused field is drawn reversed as a whole, so there the selected cells are turned back.

## Consequences

The overlay draws over content that was painted above the selected text (a positioned box over a paragraph shows the text through the highlight). Under a transform the highlight is see-through and the text is not recoloured. `text-shadow` of `::selection` and its decorations are not drawn. There is no drag and drop, no autoscroll while dragging past the edge of the view, and no primary selection. Chinese and Japanese words are not found with a dictionary. Soft hyphens and zero-width spaces are not in the copied text.
