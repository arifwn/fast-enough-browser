# 0048. The context menu

- Status: Accepted
- Date: 2026-12-27

## Context

Neither shell had a right-click menu, so there was no way to save an image, save a link or copy an address. The page driver (ADR 0043) knows what is under a point; the shells draw the menu and do the fetching, the downloading and the clipboard, in another process that treats the engine as untrusted (ADR 0021).

## Decision

### The engine says what is there

`PageSession.context_at(x, y, cells=False)` returns plain data: the point, the document's URL (also given as `frame_url`; there are no frames), the link (URL, scheme, text, the name a download link suggests), the image (the URL an `<img>` shows, `<picture>` and `srcset` chosen, and its `alt`), whether the point is on selected text and how long the selection is, and which edits the text field there takes (cut, copy, paste, select all). With no point it speaks of the focused element, for the Menu key, Shift+F10 and the terminal's key. A CSS background image is not an image here, as in Chrome, and SVG `<image>` is left out.

Nothing is followed or activated, and a sandboxed engine that answers with a navigation is ended. A text field under the point takes the focus, and the caret unless the point is on its selection, since cut and paste act on the focused field; that ends the page's selection, as a click would. A point beside a focused text field takes the focus from it, as in Chrome, so that "Select all" is then the page's. Otherwise the page's selection is left alone. A password is never given, not even in the reaction that comes with the answer, and it cannot be cut or copied.

### Long URLs stay in the engine

A `data:` image can be megabytes. `context_at` sends a URL only up to 64 Ki characters and `None` with the `scheme` beyond it. The engine keeps the link's and the image's whole URL until the next `context_at`, and `context_url("link"|"image")` gives it when the user picks an item. The bytes are not sent: a download asks `net` for the URL, which reads `data:` itself.

### The browser process decides what may be done

The URLs come from the engine, so the shell judges them again, with the address of the page that the browser process opened (`Navigator.shown_url`), never the engine's. `Navigator.refusal(url, opener=)` is the rule of a navigation from a page: a page that is not a local file may only send the browser to `http`, `https`, `data` or `about` (and what the shell's own check refuses). Open in new tab and Save are greyed out for anything else, so a web page cannot make the browser save or open a `file:` URL. Copy is greyed out only for a `file:` URL of such a page: copying a `mailto:` or `javascript:` address does nothing with it. Opening goes through `load(request, opener=)` as a middle click does. Saving goes through `Downloads.start` with the page as referrer and shows in the downloads list; a `data:` URL is given a file name from its MIME type.

### The menu

The items and their order are Chrome 158's on Linux, without what we cannot do: link items (Open link in new tab, Save link as, Copy link address, Copy link text), image items (Open image in new tab, Save image as, Copy image address), then Copy for a selection, or Cut, Copy, Paste and Select all in a field, and Back, Forward, Reload, Save page as (ADR 0049) and Select all on the page itself. Items that do not apply are greyed out. `ui/_context.py` builds the list for both shells.

## Consequences

`Downloads` asks with `cache: no-store`, so saving a picture fetches it again (a `POST` result cannot be saved as it was). There is no file chooser: files go to the downloads directory, and "Save link as" does not ask for a name; a portal file chooser over D-Bus is later work. Copy image (`image/png` on the clipboard) is not done. There is no "open in new window", "search for" or "inspect".
