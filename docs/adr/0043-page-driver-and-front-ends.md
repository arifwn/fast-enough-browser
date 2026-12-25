# 0043. A browser without JavaScript: the page driver and three front ends

- Status: Accepted
- Date: 2026-12-25
- Amends: [0003](0003-module-boundaries-and-dependency-direction.md) (new module `driver`), [0004](0004-single-distribution-with-extras.md) and [0009](0009-platform-shells-extras-and-discovery.md) (the `gnome` shell and extra are replaced by `wayland`, and `x11` follows), [0010](0010-stdlib-terminal-shell.md), [0021](0021-sandboxed-engine-process.md) (fonts in the locked process, the process for the browser's own controls)

## Context

The engine can parse, style, lay out and paint most of the web, fetch over HTTP with cookies and a cache, and decode images and fonts. None of it is usable as a browser yet: every shell's `run()` prints "not implemented yet". JavaScript is the largest piece left and is planned last ([ADRs 0040 to 0042](0040-javascript-api-and-engines.md)). Most documents, articles and forms work without it, so a browser without JavaScript is useful now and exercises everything below it.

Three ways to use it are wanted:

1. **On the command line**: render a page once, print it, exit.
2. **In a terminal**: an interactive text browser.
3. **On the Linux desktop**, GNOME first: a window.

[ADR 0021](0021-sandboxed-engine-process.md) requires the engine to run in a locked process before the browser opens web pages, and puts the first engine process together with the first shell. [ADR 0009](0009-platform-shells-extras-and-discovery.md) planned the desktop shell on GTK 4 through PyGObject, a native dependency. ui.md leaves open where the page driver lives, how the event loop works, and whether the browser's own controls are native widgets or HTML.

**A Wayland prototype.** On GNOME Shell 51, a pure Python Wayland client using only `socket`, `struct`, `mmap` and `os.memfd_create` showed a small page painted by `RasterBackend` in a window, received pointer clicks, and decoded keys through the keymap GNOME sends, with two layouts (QWERTY and Dvorak) and switching between them. That page (900 by 560, a few elements) rendered in 50 to 100 ms after a first frame of 333 ms, and swapping RGBA to the compositor's byte order cost 13 ms. GNOME offers cursor shapes, fractional scaling, the text input protocol, the clipboard and the `ABGR8888` buffer format, whose bytes are already in RGBA order, and draws no window frames for its clients. The prototype did not show moving or resizing the window, scaling, or any desktop but GNOME.

**A real page.** The English Wikipedia article on Python (1 MB, 8,469 elements) at 1200 by 800, through `net` with system fonts:

| Step | Time |
| --- | --- |
| Parse, then first paint with subresources fetched | 0.97 s, then 8.9 s |
| Repaint from the cached layout, at another scroll position | 0.18 to 0.24 s |
| After changing one control: a new `Page`'s style and layout | 2.4 s |
| ... plus loading and decoding its subresources again | 1.9 s |
| ... plus building the display list | 1.1 s |

So the first version cannot rebuild the page on every key press or focus move, and scrolling cannot repaint every frame.

## Decision

### Order

The sandbox comes first. `sandbox.lock` for Linux and the engine process with its messages (ADR 0021, steps 2 and 3) are built before any front end opens a web page. The pieces below are built alongside it, but the first front end ships only with the engine process.

On systems whose lock is not written yet (macOS, Windows), `fastenough --dump` and every shell refuse web pages and local files unless the unprotected setting of ADR 0021 is on (`--no-sandbox` on the command line), and then keep saying that pages run unprotected.

### `fastenough.driver`, in two halves

A new top-level module holds what every front end needs between "here is a URL" and "here is a frame". Its two halves live in different processes and must not import each other's dependencies; `tests/test_dependencies.py` checks both.

| Half | Runs in | Holds | May import |
| --- | --- | --- | --- |
| `driver.page` | the engine process | the document, style, layout, scroll position, focus, find, frames | `utils`, `css`, `dom`, `renderer` |
| `driver.navigator` | the browser process | history, redirects, what to do with a response, downloads, Stop, the `net.Session` | `utils`, `net` |

- **The page** takes a response (URL, headers, bytes), parses it incrementally, loads subresources through a loader, and produces frames. It takes input: scrolling, pointer events in page coordinates, keys, text, focus moves, "find this text". It never navigates by itself: following a link or submitting a form returns a navigation request (method, URL, body, referrer).
- **The navigator** fetches, keeps the history, and starts the next page. It does not start processes itself: a page factory is passed in, which runs a page in the same process (tests, `tools/render.py`, development) or through the `sandbox` client in a new engine process, one per site (ADR 0021).

**Every call and result is plain data**: numbers, strings, lists, dictionaries and bytes. A frame is either RGBA bytes with their size and scale, or rows of cells (text, colours, attributes, a link id) plus image placements with their RGBA. The engine never sends escape sequences: the browser process cleans the text and makes the terminal output itself, with the output helpers of `renderer` (cell grids, SGR, cell art, the kitty, iTerm2 and sixel encoders, the PNG writer). Those helpers must not import parsing or layout, and a test checks that importing them loads no part of the engine. The message protocol of ADR 0021 is the driver's API written down; the `sandbox` host and client translate one to the other.

### Fetching without blocking

The browser process never fetches on its event loop. The navigator runs fetches on a small pool of threads (`net.Session` allows that, [ADR 0035](0035-fetching-with-net.md)), and they post their results and progress to the loop through a wake-up pipe. Stop cancels them through their progress callbacks.

The engine's `loader=` is synchronous, so one subresource would load at a time. To avoid that, the page sends the navigator the subresources it finds once the document is parsed (style sheets, images, fonts it can see), the navigator fetches them in parallel into its cache, and the loader's requests are then answered from there. The first frame is painted when layout has what it asks for, with the status bar naming what is still loading; painting before images arrive is later work.

### Fonts in the locked process

`SystemFontSource` opens font files lazily, which a locked process cannot do. The browser process builds the font index (names, styles, coverage) and passes it to the engine process when it starts; the engine process asks for a font's bytes over the pipe by its index entry, and the browser process answers only for files in that index. A web font arrives through the loader like any other subresource. Letting the engine process read the font directories through a read-only Landlock rule was rejected, because it weakens ADR 0021's minimum that the engine cannot open files.

### State of controls, focus and the target

Form control state lives on the `dom` elements, as the HTML Standard defines it: value with its dirty flag, checkedness, selectedness. `webapi` will need it there. `renderer.forms` reads it from there instead of from attributes. The driver owns which element has focus and which is the `:target`, and `dom` answers the `pseudo_class_state` hook from a per-document record the driver sets.

### Keeping interaction fast

From the measurements above:

- **Typing into a text field** never changes layout (a field's size does not depend on its value), so the page updates that control's display list items and repaints its rectangle only.
- **Moving focus** draws the focus ring as an overlay; author `:focus` and `:focus-visible` styles are not applied in the first version.
- **Checking a box, choosing an option, jumping to a fragment** (`:checked`, `:target` and friends) rebuild style, layout and display list, with `Page` keeping its parsed style sheets, decoded images and fonts across the rebuild. On a page the size of the Wikipedia article this still takes seconds, shown in the status bar. Incremental restyling and layout are later work, needed by JavaScript anyway.
- **`:hover`** styles are not applied, so moving the pointer never re-lays out.
- **Scrolling** paints the page in strips a little taller than the viewport and keeps the painted strips in the browser process. Scrolling moves the visible window over them and asks for new strips only near the edges.

### What the first version does

- **Links**: pointer clicks, keyboard focus moving through links and controls, the URL of the hovered or focused link in the status bar, fragments (`#id`) scrolling into view, `<meta http-equiv=refresh>`.
- **Scrolling** with keys, wheel and scroll bar.
- **History**: back, forward, reload, Stop at any point of a load ([ADR 0020](0020-progress-reports-and-cancellation.md)).
- **Forms**: text fields, text areas, check boxes, radio buttons, selects, buttons, `reset`, implicit submission with Enter, and submission as `GET` or `POST` (`application/x-www-form-urlencoded`, `multipart/form-data`, `text/plain`). File inputs come with the desktop shell's file chooser.
- **Find in page**, highlighting the matches.
- **`<noscript>`** content is shown, since scripting is off.
- **Documents other than HTML**: images and plain text shown as browsers show them, anything else downloaded into the user's downloads folder, never opened.
- **Loading progress** in the status bar.

Out of scope for the first version: iframes and frames (shown as a link to their document), tabs, bookmarks and settings pages (ui.md roadmap, after the shells).

`renderer` gains hit testing (the element and text position under a point, or under a cell in text mode), drawing of find highlights and the focus ring, repainting one rectangle, and rebuilding with its caches kept.

### One event loop per process

The browser process runs one `selectors` loop that waits on everything it has: the terminal or the display server's socket, the pipes of the engine processes, the wake-up pipe of the fetch threads, the D-Bus socket, and timers. Engine work never runs in it, so the status bar keeps updating during long loads. No `asyncio`. This answers ui.md's event loop question.

### The command line

The `browser` launcher parses the options and `ui` runs the command, through the same navigator and engine process as the interactive front ends:

- `fastenough --dump URL` (or a file, or `-` for standard input) prints the page as text at the terminal's width (or `--columns N`), with a numbered list of the links at the end, as lynx does. When standard output is a terminal, colours and character-cell images follow its capabilities ([ADR 0012](0012-terminal-color-images-and-pixel-mode.md)); `--color` and `--images` override them.
- `fastenough --screenshot FILE URL` writes a PNG of `--width` by `--height` CSS pixels, or of the whole page with `--full-page`.
- The exit status says whether the page loaded, so scripts can use it.

`driver` itself needs no `ui`, so other projects can render pages headlessly without it. `tools/render.py` stays the developer's tool, running everything in one process.

### The terminal front end

The `terminal` shell of [ADRs 0010](0010-stdlib-terminal-shell.md), [0012](0012-terminal-color-images-and-pixel-mode.md) and [0017](0017-terminal-output-in-renderer.md): an address bar, the page in text mode with colours and images (or the whole page as pixels where the terminal can show images), the status bar, and the first version's features. Its controls are drawn with the terminal layer's widgets. The keys follow common terminal browsers and are listed in `fastenough --help` and on a help screen: arrows and `j`/`k` scroll, Tab moves focus, Enter follows or activates, `g` or Ctrl+L edits the address, Backspace or Alt+Left goes back, `r` reloads, `/` finds, `q` quits.

### The desktop front end: a pure Python Wayland client

The `wayland` shell replaces the `gnome` shell and the `fastenough[gnome]` extra. It is part of the base install, needs no dependency, and talks to the compositor over its socket. GNOME is the first target; KDE Plasma, wlroots compositors and COSMIC implement the same protocols. On Linux the shells are tried in the order `wayland`, `x11`, then `terminal`.

- **Protocols.** Required: the core protocol, `xdg_shell`, `wl_shm` and `wl_seat`, which every desktop compositor implements. Optional, checked in the registry, each with a fallback: `wp_cursor_shape_v1` (theme cursors instead), `wp_fractional_scale_v1` with `wp_viewporter` (integer scaling instead), `wl_data_device` (no clipboard), `zxdg_decoration_manager_v1`, and later `zwp_text_input_v3`. The protocols' XML files (MIT licence) are bundled under `tools/`, and a tool generates a Python module of opcodes and signatures from them, committed like the other generated tables.
- **Pixels.** The engine process sends RGBA (ADR 0021); the browser process writes it into double-buffered shared-memory buffers, as `ABGR8888` (no conversion) where offered and `ARGB8888` (a channel swap) otherwise, premultiplied where the window is translucent, and reports only the damaged rectangles.
- **Keyboard.** An own parser for the XKB text keymap the compositor sends: key codes, key types and levels, every group (layout) with the active one taken from the `modifiers` event, and keysyms written either as names or as numbers (GNOME writes numbers; the parser accepts both). A keysym-to-Unicode table generated from xkbcommon's keysym list (MIT licence) is package data. Key repeat follows the compositor's rate and delay. Dead keys and compose sequences come next, then input methods.
- **The browser's controls and the window frame** are an HTML document of the browser's own: the title bar, address bar, buttons and later the tab strip, styled after GNOME's look (rounded corners, shadow, light and dark styles, the accent colour). It is rendered by `fastenough` in a locked process of its own, the controls process, so the browser process imports no engine (ADR 0021); it receives only that document and the text it shows (titles, URLs), inserted as text nodes, never as markup. The controls are small (about 1200 by 90 pixels), so redrawing them is quick. The browser process composes the controls and the page into the window. The shadow and the resize zones lie in a transparent margin outside the visible window, as in GTK, with the input region set to match. The shell draws its own frame on every desktop, as Firefox and Chrome do; where the compositor offers `zxdg_decoration_manager_v1` (KDE, wlroots), a setting can ask it to draw its frame instead.
- **Scaling.** Pages and controls are painted at the device scale the compositor asks for, fractional scales included.
- **D-Bus**, with a small client of our own (SASL `EXTERNAL` authentication and the wire format over a Unix socket), for desktop portals: opening links and files in other applications (`OpenURI`), saving downloads and choosing files for file inputs (`FileChooser`), and reading the colour scheme, accent colour and font settings (`Settings`). Where a portal is missing, downloads go to the downloads folder and other applications are not opened. Accessibility through AT-SPI, which is D-Bus too, is later work.

### X11, after the Wayland shell

Once the Wayland shell works well, an `x11` shell follows, also pure Python: the X11 protocol over the server's socket with the cookie from `~/.Xauthority`, pixels through the MIT-SHM extension with a `memfd` passed over the socket (plain `PutImage` where the extension is missing), the keyboard through the XKB extension or the core keysym table, the clipboard through selections, and cursors from the cursor theme. The window manager draws the frame unless the setting above asks for the shell's own. It shares the keysym table, the controls process, the D-Bus portals, the driver and the engine process with the Wayland shell; only the protocol layer is its own. Input methods (XIM) come later, as on Wayland.

### Tests

- `driver`: headless tests of navigation, history, forms and find, in one process and through the engine process; the import checks of both halves.
- `wayland`: a fake compositor in the tests (a socket server for the protocol subset) checks the client's messages and feeds it events; keymaps recorded from GNOME and others, with several layouts, test the parser. No test needs a real display. Tests marked `compositor` run the shell against real compositors without a screen (Weston's and sway's headless backends) where they are installed, so desktops other than the developer's are checked too.
- `x11`: a fake server in the tests, and `Xvfb` where installed.
- `terminal`: driven through a pseudo-terminal (`pty`), checking what is written.
- D-Bus: a fake bus in the tests.

## Consequences

- A useful browser exists before JavaScript, and every module is exercised by it.
- The desktop shells keep the project pure Python, at the price of work GTK would do: the keymap, the window frame, cursors, scaling, the clipboard, and later input methods and accessibility. Each is a written protocol, and each is tested against a fake server.
- The browser's controls look close to GNOME's but are not libadwaita. The same HTML controls can serve future desktop shells with different styles.
- Each window costs one more locked process, for its controls.
- `dom` gains control state, `renderer` gains hit testing, partial repaint and rebuilds that keep their caches, and `driver.page` the logic that picks between them. Pages with many elements still take seconds after a change of `:checked` or `:target` state until style and layout are incremental.
- The terminal and desktop shells share the navigator, the engine process and the controls process; only their drawing and input differ.
- `pyproject.toml` loses the `gnome` extra and the `gnome` entry point, and gains `wayland` and later `x11`. ADR 0009's table and ui.md change with it.

## Alternatives considered

- **GTK 4 through PyGObject** (ADR 0009). Native widgets, input methods and accessibility for free, but a native dependency for the base use case on Linux, which the project avoids.
- **D-Bus alone.** D-Bus reaches the desktop's services, but windows, drawing and input are the display server's; no D-Bus service makes a window.
- **X11 first.** Simpler in places (the window manager draws frames), but GNOME and most new desktops run Wayland, where an X11 client runs only through XWayland, without fractional scaling. It comes second.
- **Native widgets for the browser controls.** Not available without a toolkit; drawing them by hand in pixels would be a second, smaller renderer.
- **Rendering the controls in the browser process.** Simpler and saves a process, but puts the whole engine into the process ADR 0021 keeps free of it.
- **A read-only font directory in the engine's lock.** Simpler than sending fonts over the pipe, but the engine could then read files.
- **The page driver inside `ui`.** Headless use (screenshots, other projects) would then need `ui`.
- **`asyncio` for the browser process.** Not needed: the loop waits on sockets, pipes and timers, which `selectors` handles; fetches run on threads and engine work in other processes.
- **Fetching on the event loop.** `net` is synchronous, so one slow server, or a slow name lookup, would freeze the window.
