# `fastenough.ui`

See also the [implementation notes](ui-notes.md) of each finished step.

## Purpose

The standalone browser application. It wires every other module together into a usable browser and provides the platform-specific shell: windows, tabs, address bar, navigation, input handling and the event loop. It is started by the `fastenough.browser` launcher: `python -m fastenough.browser`, `python -m fastenough` or `fastenough` ([ADR 0008](../adr/0008-browser-launcher-module.md)).

Unlike the other modules, `ui` is allowed third-party and platform dependencies. To keep the core project dependency-free, it is expected to move into its own project eventually (see [ADR 0004](../adr/0004-single-distribution-with-extras.md)).

## Scope

In scope:

- Browser chrome: windows, tabs, address bar, back/forward/reload, status, basic settings.
- Using the page driver (`fastenough.driver`, ADR 0043) and the sandboxed engine process (`fastenough.sandbox`, ADR 0021) for interactive use: turning toolkit input into driver calls and driver frames into pixels or cells. The driver itself, navigation and history included, is not part of `ui`.
- The command line front end, `fastenough --dump`, which prints a page and exits (ADR 0043).
- Platform shells, each a thin adapter that implements a small shell interface:
  - Desktop shells named after the desktop or toolkit they target: `wayland` (a pure Python Wayland client for GNOME, KDE and other Wayland desktops, [ADR 0043](../adr/0043-page-driver-and-front-ends.md)), `macos` (AppKit), `windows` (toolkit not decided).
  - Android shell.
  - The `terminal` shell, part of the base install: a modern TUI built on VT escape sequences with the standard library only, no `curses` (which Windows lacks) and no TUI framework ([ADR 0010](../adr/0010-stdlib-terminal-shell.md)). It has three output levels, picked from the terminal's detected capabilities and overridable by the user ([ADR 0012](../adr/0012-terminal-color-images-and-pixel-mode.md)):
    - **Text mode** (default): pages from the renderer's `TextBackend` with CSS colors and text attributes, reduced to the terminal's color depth (24-bit, 256, 16 or none; off with `NO_COLOR`).
    - **Character-cell images** in text mode: half blocks, quadrants, sextants, braille or ASCII, for terminals without a graphics protocol.
    - **Real images and pixel mode** on terminals with the kitty graphics protocol (kitty, Ghostty, WezTerm, Konsole), iTerm2 inline images (iTerm2, WezTerm) or sixel (foot, Windows Terminal, xterm): either real images inside the text layout, or the whole page rasterized by `RasterBackend` and shown as an image, so it looks as it would in a GUI shell, like viu does for single images. The encoders are our own, standard library only, and live in `renderer.terminal` ([ADR 0017](../adr/0017-terminal-output-in-renderer.md)).
- Settings, such as the JavaScript engine choice (`python`, `spidermonkey`, `v8`, when installed), the default page, and the shell to use.
- Shell discovery and selection: finding installed shells through entry points, which ones to try on each platform, and falling back when one cannot run ([ADR 0009](../adr/0009-platform-shells-extras-and-discovery.md)). The command line itself (`fastenough [URL]`, `--shell`, `--list-shells`, later `--js-engine` and headless commands such as `screenshot`) is parsed by `fastenough.browser`, which then calls into `ui`.

Out of scope: anything another module owns. `ui` must not re-implement parsing, styling, layout or fetching.

## Dependencies

All `fastenough` modules, plus per-shell toolkits installed through extras named after the shell: `fastenough[macos]` (PyObjC). The `terminal` and `wayland` shells need no dependency. The `windows` extra waits for a toolkit decision. Shells are imported lazily, only when probed, so a missing toolkit only affects the shell that needs it. No toolkit is required to import `fastenough.ui` itself, and the `terminal` shell needs none at all.

## Shell selection

Shells are registered in the `fastenough.shells` entry point group (shell name -> module), the built-in ones by `pyproject.toml`, so other distributions can add shells. `ui.installed_shells()` reads the group.

Each shell module provides:

- `probe() -> str | None`: `None` if the shell can run here, otherwise the reason it cannot. A missing toolkit's reason names the extra to install.
- `run(url) -> int`: start the browser. It raises `ui.ShellStartupError` if it fails before entering its event loop. With `--no-sandbox` it is called as `run(url, no_sandbox=True)`.

`ui.launch(url, name=None, no_sandbox=False)` tries the shells for `sys.platform` in this order (today `linux` tries only `terminal`: the `wayland` shell runs only with `--shell wayland`, and the `x11` shell does not exist yet):

| `sys.platform` | Shells tried |
| --- | --- |
| `linux` | `wayland` (needs a Wayland socket: `WAYLAND_DISPLAY` or `WAYLAND_SOCKET`), then `x11` (needs `DISPLAY`), then `terminal` |
| `darwin` | `macos` (needs PyObjC), then `terminal` |
| `win32`, `cygwin` | `windows`, then `terminal` |
| `android` | `android` |
| anything else | `terminal` (needs a TTY) |

It skips a shell whose probe fails and falls back, logging a warning, when `run` raises `ShellStartupError`. A shell named with `--shell` is tried alone. When nothing can run it raises `ShellUnavailableError` listing each shell with its reason. `ui.probe_shells()` backs `fastenough --list-shells`. Shells outside the platform list (for example a third-party KDE shell) are only used when named, until settings can choose a default.

## Loading progress

A slow page is acceptable, a page that is slow without saying why is not. Every shell, the terminal one included, has a status bar that names the current work and the resource it is for, so the user can see where the time goes:

| Work | What the status bar names |
| --- | --- |
| Fetching | the URL of the resource |
| Parsing a style sheet | the style sheet's URL, or that it is a `<style>` element of the page |
| Decoding an image | the image's URL |
| Running a script | the script's URL, or that it is an inline script |
| Parsing the document, computing styles, layout, painting | the page |

`dom`, `css`, `renderer` and `net` take `progress=` and can be cancelled through it, and `utils.progress.ProgressLog` keeps the timings ([renderer.md](renderer.md), "Progress and cancellation"). The terminal shell has the status bar; `js` will have to report too. The support below `ui` was decided in [ADR 0020](../adr/0020-progress-reports-and-cancellation.md):

- The engine modules report when a piece of work starts and ends, through an optional callback the caller passes in. They never import `ui`, and reporting costs next to nothing when no callback is given.
- The start is reported before the work, so the status bar names the slow item while it is running, not after it has finished.
- A page is shown before its images, backgrounds and web fonts have arrived ([ADR 0046](../adr/0046-progressive-display.md), [driver.md](driver.md), "Progressive loading"). The status bar keeps naming what loads and Stop stays available until all of it is there; the shell draws again as things arrive, at most a few times a second.
- The status bar must be repainted while the engine is busy, so engine work cannot block the shell's event loop (see "Event loop" under "Open questions").

## Shell interface sketch

Illustrative, not final.

```python
class Shell(Protocol):
    name: str

    def available(self) -> bool: ...  # toolkit importable, display present, etc.
    def create_window(self, app) -> Window: ...
    def run(self, app) -> None: ...  # enters the toolkit's event loop


class Window(Protocol):
    def surface(self) -> renderer.Surface: ...  # where the page is painted
    def invalidate(self, rect=None) -> None: ...
    def set_title(self, title: str) -> None: ...
```

The application core (tabs, navigation, the page driver) is toolkit-independent and only talks to `Shell`/`Window`. Each shell translates toolkit events into a common input event type.

## Internal structure (planned)

```
fastenough/ui/
  __init__.py
  app.py            application core: windows, tabs, settings
  loop.py           the selectors event loop of the browser process
  chrome/           the browser controls of desktop shells as HTML and CSS
  shells/
    wayland.py      Wayland shell (pure Python, ADR 0043)
    x11.py          X11 shell (pure Python, ADR 0043)
    macos.py        macOS shell (AppKit through PyObjC)
    windows.py      Windows shell (toolkit not decided)
    android.py      Android shell
    terminal.py     terminal shell (VT escape sequences, stdlib only)
  term/             terminal layer for the terminal shell
    browser.py      the terminal browser
    graphics.py     images over the screen
    output.py       frames of styled cells, raw mode, the screen
    input.py        input events and the escape sequence decoder
    input_posix.py  reading a POSIX terminal on the event loop
    input_windows.py  Windows console modes and input records
    capabilities.py colour depth, graphics protocol and cell pixel size
                    detection (environment and terminal queries), overrides
    widgets.py      line editor, status line, scrolled view, pop-up list, help
    demo.py         python -m fastenough.ui.term.demo
  wayland/          Wayland client (pure Python, stdlib only):
    __init__.py     public exports
    _protocol.py    generated protocol tables (tools/wayland_scanner.py)
    _wire.py        wire marshalling, validation and ReceivedFd
    _connection.py  non-blocking socket, object id map, EventLoop integration
    _display.py     registry, required/optional globals, wl_output scales
    _shm.py         memfd double-buffered pools, ABGR8888/ARGB8888, damage
    _window.py      xdg_surface, xdg_toplevel, geometry, input region, scaling
    _cursor.py      wp_cursor_shape_device_v1, Xcursor reader, fallback arrow
    _seat.py        wl_seat, wl_pointer frames, wl_keyboard and key repeat
    _xkb.py         XKB text keymap parser and keysym/text lookup
    data/keysyms.tsv.gz  keysym names and Unicode table (tools/update_keysyms.py)
    demo.py         python -m fastenough.ui.wayland.demo
    browser.py      the window browser
    _workers.py     the page thread and the controls thread
    _compose.py     window frame, shadow and parts into one buffer
    data/controls.html  the browser's controls
  x11/              X11 client: wire protocol, MIT-SHM, XKB, selections
  dbus.py           a small D-Bus client for desktop portals
```

The page driver lives in `fastenough.driver`, outside `ui`, so `fastenough --dump`, screenshots and other projects can use it without `ui` (ADR 0043).

## Current state

Shell discovery, probing and fallback exist (`ui/__init__.py`), as does `fastenough --list-shells`. The `terminal` shell works ("The terminal shell" below) on the event loop (`ui/loop.py`) and the terminal layer (`ui/term/`). The `wayland` shell works ("The Wayland shell" below) on the Wayland protocol layer (`ui/wayland/`, "The Wayland layer" below). The other shells are placeholders: `macos`, `windows` and `android` print that they are not implemented and return 1. The `gnome` shell and its `fastenough[gnome]` extra were removed before 0.6.0, as ADR 0043 decided; the `wayland` shell takes their place.

## The terminal shell

`fastenough [URL]` or `fastenough --shell terminal`, where `URL` is a URL or a file path. It is `ui/shells/terminal.py`, which starts `ui.term.browser.TerminalBrowser` over `driver.Navigator`. The screen has a navigation bar, a tab strip when two or more tabs are open, the page with a scroll bar, and a status bar. The status bar shows loading progress, the URL of the hovered or focused link, messages, and otherwise the page's title.

| Keys | |
| --- | --- |
| `g`, Ctrl+L, a click in the address | edit the address: a URL, a short address or a file path ("What typed text becomes" below); no search |
| `m`, F10, a click on `⋮` | the menu, with every display setting |
| `s`, Ctrl+S | save the page ([below](#saving-the-page)) |
| Ctrl+T / Ctrl+W | new tab / close tab (closing the last one quits) |
| Alt+1 to Alt+9 | that tab, 9 being the last |
| `]`, `[`, Ctrl+PageDown, Ctrl+PageUp | the next and the previous tab |
| Ctrl+Enter, a middle click | open the focused or clicked link in a background tab (a download link downloads) |
| Backspace, Alt+Left / Alt+Right | back / forward |
| `r` | reload |
| Escape, Ctrl+C | stop loading |
| Up, Down, `j`, `k` / PageUp, PageDown, Space, Shift+Space / Home, End | scroll |
| Left, Right | scroll sideways |
| Tab, Shift+Tab | focus the next or previous link or control |
| Enter, Space, a click | follow, press, check, open the list, submit |
| `/`, then `n`, `N`; Escape ends it | find in the page |
| a drag, a double or triple click | select text in the page or a field (a word, a paragraph or line) |
| Ctrl+A | select all of the focused field, or else of the page |
| Shift+arrows, Shift+Home, Shift+End, with Ctrl by words | select in a focused field |
| `y` / `Y` | copy the selection, or else the hovered or focused link's address, or else the page's / always the page's address |
| Ctrl+Y | copy the selection in the focused field, or else its text |
| Shift+drag | select text with the terminal |
| `p` | text or pixels, where the terminal shows images |
| `d` | switch between the light and dark color scheme, for this page and the following ones, without loading again |
| `a` | pause and resume animations |
| `D` | the list of downloads ("Downloads" below) |
| `?`, F1 | the list of keys |
| Ctrl+Z / `q` | stop (`fg` comes back) / quit |

`--images METHOD` (as for `--dump`: `halfblocks`, `quadrants`, `sextants`, `braille`, `ascii`, `alt`, `none`) and `--pixels` (start in pixel mode) give the starting values of the menu's settings, through `ui.launch(images=, render=)`. A cell-art method draws images as cells but keeps the protocol found (`Capabilities.protocol`), so real images and pixel mode can still be chosen.

While a text field has the focus, keys type into it, with the terminal's cursor as the caret; Tab or Escape leaves it. A `<select>` opens a pop-up list. The wheel and the scroll bar scroll.

### The bar, tabs and the menu

```
 ‹ › ↻  https://en.wikipedia.org/wiki/Python_(programming_language)      ⋮
 1 Python (programming… ✕| 2 Example Domain      ✕| +
```

- **The bar** (`ui/term/navbar.py`) is one row: back, forward, reload (stop, `✕`, while loading or while the engine works on the page), the address and the menu button. A button that cannot act is dim, the one under the pointer is highlighted, and a click does what the key does. A click in the address edits it with the caret where clicked. Under 40 columns the buttons lose their padding and under 24 forward goes, so the address keeps at least 10 cells; ` unsandboxed ` shrinks to ` ! ` where it has to.
- **Glyphs** `‹ › ↻ ✕ ⋮ « »` and the menu's `✓` are East Asian width N, one cell in every terminal (`←`, `≡` and `×` are width A). Where the locale is not UTF-8 they are `< > R x = < >` (and `*`): `capabilities.utf8_locale` reads `LC_ALL`, else `LC_CTYPE`, else `LANG` (`LANG=C` counts over the `LC_CTYPE` that CPython sets itself in the C locale), and Windows counts as UTF-8. These glyphs have ASCII forms, and the menu also draws its box, scroll arrows and cut mark in ASCII (`~` for `…`); the scroll bar, the pop-up list's box and `…` elsewhere are not replaced. The tabs are separated by `|`, the box drawing bar being width A.
- **Tabs** (`ui/term/tabs.py`): a strip in row 1, only with two or more. Each tab is 10 to 24 cells, the active one highlighted, a loading one marked `↻`; when they do not fit, the strip scrolls to keep the active one visible, with `«` and `»`. A click switches, on `✕` closes, on `+` opens; a middle click closes. A link with a `target` (`driver.md`) opens in a new tab that is shown.
- Each tab has its own `Navigator`, and so its own engine process; all share one `net.Session` (cookies and cache) and one page factory. At most 32 tabs. A tab keeps its last frame, so switching shows it at once; it is rendered again only if the size or a setting that changes its frame did ("Settings" below). A background tab keeps loading but draws nothing and runs no animations. Closing a tab closes its navigator and engine. One more tab costs one more engine process: measured on Linux (PSS), 48 MiB with a small page and 134 MiB with 283 KiB of HTML (5,000 paragraphs), so 32 large pages could take several GiB; the limit bounds the number, not the memory.
- A scroll is shown at once ([ADR 0051](../adr/0051-input-first-scrolling.md)): the rows of the last frame move, those not drawn yet are the canvas colour, and the frame is made on a thread while the terminal is still read. Home and End, sideways scrolling, a drag of the scroll bar to either end and keys a focused element takes wait for the engine as before. Fixed and sticky boxes move with the rows until the frame arrives, and images cut by the edge of the page are cropped.
- Other engine calls block, for background tabs too: while a background page is parsed the status line names its tab, keys wait, and Escape or Ctrl+C stops that call.
- Ctrl+W deletes a word while the address or find bar being edited has text, and closes the tab otherwise. `]` and `[` type into a focused text field, as `m` does.
- **The menu** (`widgets.Menu`) opens under `⋮`: the actions (new tab, close tab, reload, find in page, copy page address, save page as, downloads, help, quit) with their keys, a separator, and one item per setting with its current value. Items that cannot run are dim and skipped. Enter or a click runs one or opens a setting's list, as Right does; the list takes the menu's place, under a title. Left, Escape, Backspace or a click on the title go back; Escape at the top, `q`, `m`, F10, Ctrl+C or a click outside close the menu. Choosing a value applies it and closes. The menu is as wide as its longest row, at most the screen, and scrolls when it is too tall; where it is too narrow, values and hints are cut short or left out. Without a UTF-8 locale it is drawn in ASCII (`* > <` for `✓ › ‹`, `+-|` for the box).

### Downloads

One `driver.Downloads` serves every tab; its pipe is on the shell's loop, and files go to the user's downloads folder ([ADR 0044](../adr/0044-downloads.md)). The shell keeps the list in `$XDG_STATE_HOME/fastenough/downloads.json`, so it is there after a restart; nothing starts by itself. A download starts from a response the page cannot show or a `<a download>` link, and the tab is free at once. Ctrl+Enter or a middle click on such a link (same origin or `data:`) downloads it from the tab it is in and opens no tab, in both shells (in the window: a middle click or Ctrl+click). While no page loads, the left of the status bar shows the running download (name, percent or size, speed, and how many more), before the address of a hovered or focused link. When one ends, the bar says `downloaded NAME` or `download failed: NAME: why` for 6 s.

**The context menu** ([ADR 0048](../adr/0048-the-context-menu.md)). A right click on the page, or `c` (when nothing takes typing) or Shift+F10 (also from a field) for the focused element, opens a `widgets.Menu` at the cell, kept inside the screen, with the items of the window's menu (`ui/_context.py`): open a link or image in a new tab, save it, copy its address or a link's text; copy a selection; cut, copy and select all in a field; back, forward, reload and select all on the page. There is no Paste, since a terminal program cannot read the clipboard: paste with the terminal's own key. Cut removes the text only when all of it was written to the clipboard (`OSC 52`; a terminal that ignores it loses it, as with any copy). A right click elsewhere moves the menu, and Escape, `q`, `m`, F10, Ctrl+C or a click outside close it. A terminal that keeps the right click for itself never sends it. `c` opens the menu under the mouse instead when the mouse has moved over the page since Tab last moved the focus (the shell tracks every move, mode 1003), for terminals that keep the right button for their own menu; Shift+F10 always follows the focus.

`D`, or Downloads in the menu, opens the list (`ui/term/downloadlist.py`), the newest first, each with its name, state and size, and path. Up, Down, `j`, `k`, the wheel or a click select; `p` pauses or resumes (the state says `paused at …`, with `will start over` when it cannot go on from there; the status bar says `paused NAME` for 6 s), `c` cancels, `r` retries (from where it stopped, if the server allows), `x` or Delete takes a finished one off the list (the file stays), `y` copies the path through `OSC 52`, and Escape, `q` or `D` close. Nothing opens a file or a folder: that would mean the browser process starting other programs (`xdg-open`) on what a web server sent. (`D` because Ctrl+J, Chrome's key on Linux, is Enter in a terminal.)

Quitting while a download runs (`q`, the menu, closing the last tab) says so and what will happen, and does nothing; a second time within 6 s quits. Resumable downloads are then paused and kept, the others cancelled and their partial files deleted. Paused ones do not make it ask. Asking, rather than only reporting, because a stray `q` would otherwise throw away a long download. `SIGTERM`, `SIGHUP` and a closed terminal quit at once.

### Saving the page

[ADR 0049](../adr/0049-saving-a-page.md), in both shells (`ui/_saving.py`).
`s` or Ctrl+S in the terminal, Ctrl+S in the window, or "Save page as" in either menu or the context menu of the page
menu, asks **HTML only** (the document as it came, without asking for it again)
or **Complete** (`NAME.html` with a `NAME_files` folder of its style sheets,
images and scripts); the last answer of the session is chosen, "Complete" at
first. A page that is not HTML saves as its own file. There is no file chooser:
it goes to the downloads folder, is listed with the downloads (where it can be
cancelled, not paused or retried), and the status line says
`Saved NAME to FOLDER`, with how many files were left on the web. An error page
or `about:` says that it cannot be saved. Frames are not saved.

### Settings

| Setting | Choices | Starts as |
| --- | --- | --- |
| Images (text mode) | real images (the protocol's name; dim without one), half blocks, quadrants, sextants, Braille, ASCII, alt text only, hide images | `--images`, else what the terminal can |
| Display | text, pixels (dim without a protocol); also `p` | `--pixels`, else text |
| Fonts (pixel mode) | system, bitmap; "Reload to apply" | `--fonts`, else system |
| Color scheme | light, dark, follow terminal; `d` picks light or dark | `--color-scheme`, `FASTENOUGH_COLOR_SCHEME`, else light |
| Colors (text mode) | the page's, the terminal's | `--colors`, else the page's |
| Color depth | true color, 256, 16, none | what the terminal is found to do |
| Animations | play, pause; also `a` | play |

- **Images and Display together.** The image method is for text mode. Pixel mode sends the whole page as a picture through the protocol, whatever the method is, and the method applies again on going back to text. With real images, the cells under them are half blocks (ASCII at depth none).
- **Following the terminal** uses the background found when the shell started (light when unknown); it is not asked again.
- **Fonts** are given to an engine process when it starts, so a change applies to pages loaded afterwards. `ui/_factory.PageFactory`, which the window uses too, keeps one page factory for each choice. "Reload to apply" reloads the tab shown, and is offered when its page was made with the other fonts; the shell does not reload by itself, which would lose what was typed into a form.
- **Other tabs.** A tab's last frame remembers its size, mode and image method (`Tab.view_key`), its color scheme and the colors its cells were converted with; what differs is redone when the tab is next shown. Colors and color depth ask nothing of the engine (`TerminalBrowser._convert_cells`, `Screen.set_depth`), except that the depth changes the cells under real images.
- Settings last for the session. There is no config file yet.

- **Images**, SVG and CSS background images included (`renderer.md`, "Images in text mode"), are drawn in character cells, or with the kitty, iTerm2 or sixel protocol where detected. kitty keeps an image once sent; sixel and iTerm2 images are drawn again when text under them changes, and the screen is cleared when they move. **Pixel mode** shows the page as `RasterBackend` paints it, with the installed fonts unless `--fonts bitmap`, at a scale of the cell height over 16, with the two bars still text. The shell asks for frames with `base=`, so a scroll brings only what changed from the engine, and cuts the picture into one image for each row of cells. A row that looks as one of the last frame did is that image, wherever it is now: kitty places the image it holds again, and only new rows are transmitted; sixel and iTerm2 rows are not encoded again, and a row that stays the same at its place is not written, but every row that moved is (no scroll region is used, as terminals differ in what it does to images). A menu or list hides only the rows it covers.
- **Animated GIFs** play. A one-shot timer gives the engine the time that passed (`advance_animations`) and the shell repaints what came back: in text mode the changed cells, in pixel mode cell-aligned patches over the page's picture, which the terminal keeps. At most ten steps a second, and no sooner than four times what each of the last two took. A key pressed while a step runs (decoding a long GIF takes seconds) stops the step, is handled at once, and the step is tried again after 1 s, doubling up to 8 s while keys keep interrupting it. The timer stops when nothing in view animates, while help or a list is open and while paused; time spent suspended does not count. Escape during such a decode stops it and pauses. With kitty a new frame is placed before the old image is deleted; sixel and iTerm2 draw it over the old one (the rows are written again first when the frame has transparency). Not tried in a real kitty, iTerm2 or sixel window, only against what is written to a pseudo-terminal.
- **Sandbox.** Pages run in locked engine processes (`sandbox.SandboxPages`, one per page), as with `--dump`. Where the lock is not sufficient, everything but `about:` is refused, with a message in the page area, unless `--no-sandbox` is given; that runs pages in the shell's process, and the address bar then says `unsandboxed`. Starting the first engine costs about half a second before the screen appears.
- **Long loads.** Fetches run on the navigator's threads. Parsing, styling and layout still run in the shell's process, so the loop cannot turn meanwhile: the page's progress callback repaints the status line and reads the terminal, and Escape, Ctrl+C or `q` raise `ProgressCancelled` there (at most every 0.1 s, at the engine's next report). A frame stopped this way is not tried again until something asks for it. This changes when the navigator drives the engine process asynchronously.
- `_pages()` in `ui/shells/terminal.py` is the one place that chooses where pages run; `TerminalBrowser` takes the factory with the reason pages are refused, or `None`.

**Selecting.** A press on the page or a field and a move with the button held select, as in a desktop browser; letting go anywhere ends the drag, on the bar too, where nothing is pressed by it. Presses on the same cell within 0.4 s count as double and triple clicks. Terminals keep Shift+drag and Shift+click for their own selection and send the program nothing, so there is no Shift+click in this shell. `y` copies what is selected before anything else, so that one key copies what is highlighted; the status line says which it took, and `Y` always means the address. Ctrl+C keeps its meaning (stop).

**Copying** writes `OSC 52` (`Screen.copy`), so it also works over ssh. The text is at most 100 KB of UTF-8 and has no control characters but newlines and tabs. A password field is not copied. The terminal does not answer, so the status bar says "copied" even where the terminal does not obey: some terminals ignore the sequence, ask first or need it enabled (xterm: `disallowedWindowOps`). On the Linux console, with `TERM=dumb` or without a terminal nothing is written and the status bar says so.

**tmux** (checked with 3.8) drops a program's `OSC 52` by default: `set-clipboard` is `external`, and only `on` accepts it. Its passthrough wrapper is dropped too unless `allow-passthrough` is `on`. With `TMUX` set both forms are written, so either option is enough (`set -s set-clipboard on`, the better one, or `set -g allow-passthrough on`). GNU screen is not handled.

**Pasting** uses bracketed paste, so pasted text is never taken for keys. It goes to the address bar, the find bar or the focused text field, and is ignored otherwise. Control characters are dropped. A textarea keeps line ends and tabs; other fields and the find bar turn them into spaces, leaving out line ends at the end; the address bar drops line ends, so a wrapped URL joins up.

**Selecting** text with the mouse is the terminal's: since the shell asks for mouse reports, hold Shift while dragging (some terminals use another modifier, such as Option in iTerm2).

Not done: bookmarks, iframes, file inputs, a settings file (the menu's settings last for the session; color depth has no command line flag), and Windows has not been tried.

## The Wayland shell

`fastenough --shell wayland [URL]` opens one window. It is `ui/shells/wayland.py`, which starts `ui.wayland.browser.WaylandBrowser` over `driver.Navigator`. It needs no dependency. `probe()` refuses, with the reason shown by `--list-shells`, outside Linux, without `WAYLAND_DISPLAY` (or `WAYLAND_SOCKET`) and when the compositor lacks a required global. It is not in the `linux` default order yet.

The window has a tab strip when two or more tabs are open, a controls bar (back, forward, reload or stop, the address, the menu button) over the page, a status bubble in the bottom left corner of the page for loading progress, the hovered link and messages, a find bar and a list for `<select>`.

| Input | |
| --- | --- |
| Ctrl+L, a click in the address | edit the address: a URL, a short address or a file path ("What typed text becomes") |
| Alt+Left / Alt+Right, the mouse's side buttons | back / forward |
| F5, Ctrl+R | reload |
| Escape | close the list or find bar, restore the address, or stop loading |
| Wheel, touchpad | scroll; with Shift sideways |
| Dragging a scroll bar, a press on its track | scroll |
| Up, Down, Left, Right / Page Up, Page Down, Space, Shift+Space / Home, End | scroll |
| Tab, Shift+Tab | focus the next or previous link or control |
| Enter, Space, a click | follow, press, check, open the list, submit |
| Ctrl+F, then Enter, Shift+Enter; Escape | find in the page |
| Ctrl+T, the strip's `+` | a new tab, with the address focused |
| Ctrl+W, a tab's cross, a middle click on a tab | close the tab; closing the last one closes the window |
| Ctrl+Tab, Ctrl+Shift+Tab, Ctrl+Page Down, Ctrl+Page Up | the next and the previous tab |
| Alt+1 to Alt+9, Ctrl+1 to Ctrl+9 | that tab, 9 being the last |
| Middle click or Ctrl+click on a link | open it in a background tab (a download link downloads) |
| A drag, a double or triple click, Shift+click | select text in the page, a field, the address or the find bar |
| Ctrl+A | select all of the field or bar with the focus, or else of the page |
| Shift+arrows, Shift+Home, Shift+End, with Ctrl by words | select in a field or bar |
| Ctrl+C | copy the selection; without one the address or find text being edited, the focused link's address, or the focused field's text |
| Ctrl+Shift+C | copy the selection, without one the page's address |
| Ctrl+X | cut the selection in a field or bar, without one all of it |
| Ctrl+V, Shift+Insert | paste into the address, the find bar or the focused field |
| F10, Alt+F, the `⋮` button | the menu |
| Ctrl+plus, Ctrl+minus, Ctrl+0 | zoom the tab in, out, back to 100% |
| Ctrl+Q, the close button | quit |
| Ctrl+J, Ctrl+Shift+Y, the downloads button | the list of downloads |
| Ctrl+S | save the page |
| Drag an empty part of the bar or strip / double click it | move / maximize |
| Drag an edge or corner | resize |

The cursor is a hand over links, a text cursor over fields and the arrow elsewhere, with resize cursors at the edges.

**The menu** is drawn by the controls page over the top of the page, under the `⋮` button: new tab, close tab, reload, find, copy address, zoom, color scheme, fonts, animations, help, save page as, downloads and quit (`ui/wayland/_menu.py`; it uses the same list widget as a `<select>`, so it scrolls where the window is low). Up and Down move, Enter or a click chooses, Right opens a list, Left goes back, Escape goes back and then closes; the pointer highlights a row; a press outside closes the menu and, on the page, does nothing else. A new window size or switching tabs closes it. **Copy address** calls `WaylandBrowser.copy_text`, which only says "Copied" until there is a clipboard. **Help** is a fixed panel of the keys in the controls document, 600 by 342 px, cut in a smaller window; any key or a click closes it.

**The context menu** ([ADR 0048](../adr/0048-the-context-menu.md)). A right press on the page, or the Menu key or Shift+F10 for the focused element, opens a list at the pointer (at the element for a key), kept inside the window, in the same list widget as the menu, with separators. It offers what Chrome 158 on Linux does that we can: on a link **Open link in new tab** (in the background), **Save link as**, **Copy link address** and **Copy link text**; on an image **Open image in new tab**, **Save image as** and **Copy image address**; **Copy** on selected text; **Cut**, **Copy**, **Paste** and **Select all** in a field; and on the page itself **Back**, **Forward**, **Reload**, **Save page as** (the same choice as Ctrl+S) and **Select all**. What does not apply is greyed out. Saving goes to the downloads folder and shows in the downloads list; there is no file chooser, and a saved file is fetched again. A web page's `file:` link or image cannot be opened, saved or copied (`ui/_context.py`). Escape or a press outside closes it, and a right press elsewhere moves it; scrolling, a new page, a tab switch or a resize close it. A right press beside a text field takes the focus from it.

**Downloads** ([ADR 0044](../adr/0044-downloads.md)). One `driver.Downloads` serves every tab, its pipe on the compositor's loop. Once there is a download, a button with a bar under it appears beside the menu's; the bar shows how much of the running ones has arrived (half where a size is unknown). The button, Ctrl+J (Chrome's key on Linux) or Ctrl+Shift+Y (Firefox's) open the list, newest first, in the menu's list widget; choosing one gives cancel, pause or resume, retry, remove from the list and copy path. Downloads in the `⋮` menu opens the same list, also with nothing in it. A list kept from the last run (the same state file as the terminal's) brings the button back at the start. Nothing opens files or folders. The status bubble says when a download starts, ends or fails. Quitting or closing the window with downloads running (Ctrl+Q, the close button, the compositor's close, closing the last tab) only says so; a second time within 6 s quits, pausing what is resumable and cancelling the rest, for the same reason as in the terminal shell. Signals and a lost display quit at once.

**Zoom** (50% to 300%, per tab, not remembered per site) lays the page out in a viewport that much smaller and paints it that much larger; the controls are not zoomed.

**Settings** apply to every tab and last for the session. The color scheme changes the controls and the pages at once (a hidden tab's when it is next shown), without loading again. Fonts (installed, or the built-in bitmap font) are given to an engine when it starts, so they apply to pages loaded afterwards; the fonts list offers "Reload to apply" while the tab's page has the other ones. The controls keep their fonts. Animations are Play or Pause for every tab ("Animations" below). No key sets it, as browsers have no common one.

**Clipboard.** Copy and cut take the selected text ([ADR 0047](../adr/0047-text-selection.md)), with no-break spaces as spaces; without a selection they take a field whole. A password field's text is never taken. A paste goes into the address, the find bar or a focused text field or textarea, without control characters; line ends are dropped from the address and become spaces in other one-line fields, while a textarea keeps them (the terminal shell's rules, `ui/_text.py`). `ui/wayland/_copying.py` reads the field in a job on the engine's thread, after what was typed before the key, and the same job clears or fills it, so keys pressed after a cut apply to the emptied field. A paste is dropped if the keys went to another of address, find bar and page, or the page changed, while the clipboard's owner was writing. The status bubble says "Copied", "Copied link address", "Nothing to copy", or "Pasted N characters" when the text was cut at 1 MiB. `WaylandBrowser.copy_text(text)` is for other parts of the window.

**Controls.** They are `data/controls.html`, the browser's own document, with a light and a dark style (`--color-scheme`; `terminal` means light here). They run in a `PageSession` of their own, in a locked engine process, so the browser process imports no engine module. URLs, titles and option labels are set with `PageSession.update_elements`, as text and attribute values, never parsed as markup. A button is a link to `fastenough:NAME`: the driver returns it as a navigation request, which the shell runs as a command. Only the controls' requests are read so; a page that links to `fastenough:close` goes to the navigator, which does not know the scheme.

**Window buttons.** Minimize, maximize or restore, and close are always at the end of the topmost row, in the top right corner: in the tab strip when it is shown, else in the bar, and never pushed down under the strip. They are 28 px, at the same place in both rows, 9 px below the window's top, so they do not move when the strip appears. The rest of the topmost row, where it is empty, drags the window and a double click there maximizes it. The side is a setting of the layout, `WaylandBrowser(controls_side=)`: `"right"` (the default, which the shell uses) or `"left"`, which puts them in macOS's order (close, minimize, maximize) at the start of the row. No desktop preference is read.

**Tabs.** A link with a `target` opens a new tab in front (the navigator gets the opener's URL, so a web page cannot open a local file that way); a `POST` form with a `target` submits in its own tab. At most 32 tabs (`ui/_factory.MAX_TABS`, as in the terminal). The strip is one 38 px row above the bar (high enough for the window buttons at the bar's height; the tabs sit at its bottom), shown with two or more tabs: each tab has its title (its address while it loads, with a dot), cut with `text-overflow`, and a cross, and a `+` follows. Tabs are 100 to 220 px wide; when more would not fit, the strip shows those around the current one, with arrows to the rest (`ui/wayland/_tabs.py`). A tab keeps its page (so scroll position and page focus), where keys go, what was typed into the address, its find bar and count and its status message. Only the tab shown is rendered; switching shows its last frame at once and renders again if the window's size, scale or color scheme changed meanwhile. A hidden tab keeps loading and its title follows in the strip. A closed tab's engine is ended at once, without the window waiting for it.

**Threads.** A call into an engine waits for it, for seconds on a long page. So each tab has a thread with its navigator and the controls have another, each with its own `EventLoop`, and the thread that talks to the compositor calls no engine: the window answers `xdg_wm_base.ping` and draws its controls while a page is laid out. One thread for all tabs' navigators would have let a hidden tab's long layout hold up the shown tab, and one Stop flag would have stopped the wrong tab. All tabs share one `net.Session` and one page factory (`SharedPages`), so there is one font index and one engine started ahead of time, not one per tab; `SandboxPages` guards its spare engine with a lock for this. Without a sandbox each tab has its own in-process factory. There is never more than one page render under way per tab; what is asked for meanwhile (resizes, scrolls) becomes one more. Until it arrives the old frame stays where it was, cut at the window's edge or padded with the background, not stretched. Stop, a new address and back or forward cancel a render through the progress callback. The next page's engine is started after a frame is shown (`SandboxPages.prepare`).

**Memory and threads**, on a GNOME desktop with the sandbox (PSS from `smaps_rollup`):

| | browser process | threads | engine processes | total |
| --- | --- | --- | --- | --- |
| 1 tab, a small page | 56 MiB | 4 | 3 of 47 to 51 MiB | 203 MiB |
| 5 tabs | 75 MiB | 12 | 7 of 45 to 50 MiB | 417 MiB |
| 1 tab, 1000 paragraphs | 95 MiB | 4 | 3 of 47 to 55 MiB | 246 MiB |
| 5 tabs | 105 MiB | 12 | 7 of 46 to 55 MiB | 475 MiB |

A tab costs one engine (the controls and the spare are the other two) and two threads (its own and a fetch thread).

**Pixels.** Pages and controls are painted at the compositor's scale, fractional ones included, with the system's fonts. The window is composed from the frames into one buffer; only the changed rectangles are damaged, but the whole buffer is copied on each commit.

**Scrolling** ([ADR 0045](../adr/0045-scrolling.md)). The window asks for a frame with the number of the one it holds, so a scroll brings only the strip that came into view and how far the rest moved; it moves the pixels of the frame it holds, composes the window from them as before and damages the page's area (all of its pixels moved). Wheel and touchpad events that arrive while a frame is being drawn are summed into the next one. A thin scroll bar (`ui/wayland/_scrollbar.py`) has a strip of 12 logical pixels of its own at the right of a page longer than the view, and one at the bottom of a wider one; its thumb can be dragged, and a press beside it brings it there. The window asks the engine for it with `frame_pixels(scrollbar=)`, and the page is laid out beside the strips, as Chrome does with its classic bars: the layout and `clientWidth` are narrower, media queries and viewport units see the whole view. A bar that was needed without it stays even if the page fits beside it, `overflow: hidden` on the viewport gives none and `overflow: scroll` always one. The window's resize zone runs over the outer pixels of the strip as along any other side.

Measured through the shell's own handlers on a 1100x804 page frame, the median 40 px step from the scroll to the drawn window, on 2026-12-26 (before, then after): a generated page of 150 sections 52 ms and 8 ms at scale 1 (on the desktop's compositor), 3.4 s and 29 ms at scale 2 (a fake compositor); the English Wikipedia article on Python 234 ms and 30 ms, and 4 s and 65 ms.

**Animations.** Animated GIF, WebP and APNG images play (`PageSession.advance_animations`, as in the terminal shell). The clock is on the shown tab's page thread (`PageWorker.animate`), never on the compositor's loop.

- It runs while the frame on screen is the newest one: not while a frame is being rendered, is due or another page is on its way, not for a hidden tab, not while the window is `suspended`, and not when paused. A page with nothing moving in view takes one step after a frame, learns that (`next_ms` is `None`) and sets no timer. Starting again takes the time that passed, so a hidden tab resumes where it would be; after Pause it does not catch up.
- One step is in flight. After a step that changed something, the next waits until the browser has committed the patches and the compositor has answered with a frame callback. Steps never queue, and a window that gets no callbacks (covered, on another workspace, or a compositor without `suspended`) stops after at most one.
- Pacing: at least 16 ms between steps (one refresh; a GIF asks for 20 ms at the least), and at least twice what a step costs, the cost being the engine call plus composing and committing, the smaller of the last two so that the step that decodes the frames does not count. So stepping takes at most half of the time, and later frames are skipped by elapsed time. The terminal shell's 100 ms floor and factor of four suit a terminal, which has to parse what it is sent.
- A step that has run for 30 ms is cancelled when a load, a command, a render, an input (not a pointer move) or a clipboard job waits; the clock then holds for 1, 2, 4 and at most 8 s (a new page starts without the hold) and a fresh frame is rendered. A shorter step is left to finish, so input can wait that long. With a 500x400 GIF of 120 frames, whose first step decodes for 1.0 s, a scroll 0.2 s into it had its frame in 8 to 116 ms, and the image played about 2 s later.
- The patches are copied into the tab's frame, and only their rectangles of the window are composed again (from the frame and the controls, so the status bubble, find bar and menu stay on top) and damaged. Composing the whole window took 4.7 ms of CPU per step, the rectangles 1.0 to 1.4 ms.

`prefers-reduced-motion` is not honoured: the window reads no desktop setting. A reader of the desktop's preference would set `paused` in `WaylandBrowser` at start and give `MediaContext` its value for pages.

Measured on a headless mutter 51 (not a monitor; 1100x750, scale 1, 8 cores, load about 1.5), with GIFs of 500x400 (50 ms a frame), 240x180 (20 ms) and 64x64 (100 ms) and a WebP of 200x150 (40 ms) on one page: 20, 41 to 45, 10 and 25 changes a second of the 20, 50, 10 and 25 asked; the browser process 32 to 39% of one core and the page's engine 24 to 31%; scrolling while playing took 13 to 17 ms (median) from the scroll to the commit, as when paused (14 to 15 ms); paused or minimized, under 2%.

**Sandbox.** As in the terminal shell: without a sufficient lock only `about:` pages open unless `--no-sandbox` is given. Then web pages run in the browser process and the bar says `unsandboxed`. The controls stay in a locked process where one is possible, and run in the browser process where not.

**Measured** through the tests' compositor at 1100x750, from the input event to the changed pixels, on a loaded machine (load average about 8; runs differed by up to 2x):

| | scale 1 | scale 2 |
| --- | --- | --- |
| simple page: type in a field | 17 to 27 ms | 54 to 56 ms |
| simple page: type in the address | 9 to 160 ms | 22 to 53 ms |
| simple page: click a link | 0.6 to 0.9 s | 1.0 to 1.3 s |
| simple page: change the width | 70 to 290 ms | 0.9 s |
| saved Wikipedia article (1 MB): Page Down | 0.16 to 0.55 s | 0.68 s |
| saved Wikipedia article: Tab | 1.5 to 3.2 s | 1.8 to 1.9 s |
| saved Wikipedia article: change the width | 5.7 to 9.9 s | 6.2 to 6.3 s |

Not done:

- Input methods, dead keys and compose.
- Dragging past the edge of the window does not scroll, and selected text cannot be dragged.
- The primary selection (middle click paste), drag and drop, and handing the clipboard to a clipboard manager on exit (GNOME keeps copied text itself; elsewhere it may be gone once the window closes).
- A paste arrives when the clipboard's owner has written it (at most 2 s); a key pressed before that, a Tab too, is applied first.
- History and bookmark pages, settings. A tab cannot be dragged to another place.
- D-Bus portals: no file chooser for file inputs, no opening of other applications, and the desktop's colour scheme and accent are not read. Nothing opens downloaded files.
- Server-side decorations: the shell always draws its own frame.
- A click in a field does not place the caret, which goes to the end.
- A change of height alone lays the page out again.
- Ctrl shortcuts need a keyboard layout with Latin letters.

### Scrolling shows at once

The window shows a scroll before the engine draws it
([ADR 0051](../adr/0051-input-first-scrolling.md)): the frame it holds is
moved, the parts it does not cover are the canvas colour, fixed and sticky
boxes stay where they are, and the scroll bar follows. The engine is asked for
the latest position only, and a render that is painting a place already out of
view is cut short (never two in a row). A press on a part not drawn yet does
nothing. When idle it has the engine draw half a view more above and below
(mostly the way last scrolled), so that a step usually shows real pixels.
Arrows, Page Up and Down, Space, Home and End scroll at once while no
element of the page has the keys.

Not done: a sticky box does not start or stop sticking until its frame; a
transformed box, a fixed background and a box over half the frame move with the
page; an extension is cut short only while it paints; animated images in the margins may be stale until their next step; keys
that go to a focused element wait for the engine.

## Color schemes and colours

These apply to the terminal shell and to `--dump`; `--color-scheme` also to `--screenshot`. The launcher passes them to a shell's `run(url, color_scheme=, colors=)` only when they are not the defaults.

- `--color-scheme {light,dark,terminal}` is the preference pages get; they decide for themselves through `prefers-color-scheme`, `color-scheme` and `light-dark()`, and a page without dark support stays white. `terminal` is dark when the terminal's background is dark, and light when it is light, unknown, or there is no terminal to ask (`--screenshot`, or `--dump` with standard input or output not a terminal). The default is `light`, or `FASTENOUGH_COLOR_SCHEME` when set (same values; the flag wins; another value is a usage error, an empty one is as unset).
- `--colors {page,terminal}` is how text mode draws. `page` (default) draws what the page says, an unset colour being white background or black text. With `terminal` (`ui/term/colors.py`), a cell whose background is unset or within 16 per channel of the canvas colour keeps the terminal's own background, and unset text on it the terminal's own text colour; unset text on a kept (coloured) background is black, as the page has it. A text colour with a WCAG contrast below 3:1 against what it is drawn on (the cell's background, or the terminal's, taken as black when unknown) has its HSL lightness flipped, keeping the hue, and becomes the terminal's text colour if that is still not enough. Cells with block, quadrant, sextant or Braille characters (`renderer/backends/cellart.py`) are never changed. It does not change pixel mode.

Limits of `--colors terminal`: `ascii` character art is treated as text; a blank cell of one colour inside an image is treated as background.

### What typed text becomes

The command line's `URL`, the terminal's address bar and the window's all go through `ui/dump._target`, which decides as browsers do, without a search engine. In this order:

1. `-` is standard input (not in an address bar).
2. An existing file or directory (absolute, relative, `~`, or a bare name) is a `file:` URL. An existing file wins over a host of the same name.
3. `https:`, `http:`, `file:`, `about:` and `data:` URLs are used as written.
4. A path that begins with `/`, `./`, `../` or `~` and does not exist is an error.
5. A host with an optional port and path (`example.com`, `example.com/a?b`, an internationalized name) goes to `https://`; `localhost`, `*.localhost` and IP addresses (`127.0.0.1`, `[::1]:8080`) go to `http://`. A host has no spaces, and a name other than `localhost` needs a dot.
6. A URL with another scheme (`mailto:`) is passed on, and the navigator says what it cannot do with it.
7. Anything else is an error that asks for a URL or a file path.

A name that ends like a file and not like a domain (`page.htm`, `notes.txt`, `a.png`, with no path after it) is a missing file, not a host; endings that are also top-level domains (`.md`, `.py`, `.sh`, `.zip`) stay addresses.

**The command line front end** (`ui/dump.py`) works:

- `fastenough --dump URL` prints the page as text, `URL` being a URL, a file path or `-` for standard input, at the terminal's width or `--columns N`, with the links numbered and listed at the end. When standard output is a terminal it uses its colours (`NO_COLOR`, `COLORTERM`, `TERM`) and draws images in cells; `--color` (`truecolor`, `256`, `16`, `none`) and `--images` (the choices of `tools/render.py`) override that. In a pipe the output is plain text with images as their `alt`.
- `fastenough --screenshot FILE URL` writes a PNG of `--width` by `--height` CSS pixels (1024 by 768), or of the whole page with `--full-page`, cut at 16384 pixels. Text is drawn with the installed fonts (`--fonts system`, the default: the browser process indexes them and the engine process reads the files it needs through it, `SandboxPages(fonts=True)`), or with the built-in Spleen bitmap font (`--fonts bitmap`, the output of 0.6.0 and before). The terminal shell takes the same option for its pixel mode (`ui/shells/terminal.py` `_pages`, passed by `ui.launch(fonts=)` only for `bitmap`); `--dump` and text mode measure in cells and are unchanged, and `--dump --fonts` is a usage error.
- The page runs in a locked engine process (`sandbox.SandboxPages`, one per page), so web content needs no option. The browser process reads files and standard input itself and sends the bytes. Whether the lock is sufficient is decided once per run from the engine's ready report; where it is not (macOS, Windows, a kernel without Landlock), everything but `about:` is refused unless `--no-sandbox` is given. `--no-sandbox` runs the page in this process on any system and warns that it runs unprotected.
- The exit status is 0 when the page loaded, 1 when it did not (also for an HTTP error status, whose page is still written) and 2 for usage errors.
- A `<meta>` refresh of up to 5 seconds is followed, at most 5 times. What cannot be shown is reported, not saved.
- While loading, a status line on standard error names the resource, when that is a terminal. Messages have their control characters replaced.

## The event loop

`ui.loop.EventLoop` is the browser process's one `selectors` loop (ADR 0043): readers and writers on file descriptors, one-shot and repeating timers on the monotonic clock, `call_soon_threadsafe` for other threads (through a wake-up socket pair) and `add_signal` (through `signal.set_wakeup_fd`, main thread only). Each turn runs the callbacks that were ready when it began, so none starves the others. An exception in a callback is logged on `fastenough.ui` and the loop goes on. On Windows only sockets can be watched.

## The terminal layer

`python -m fastenough.ui.term.demo` shows it working; it loads no page.

- **Images** (`graphics.py`). `Screen.draw(frame, cursor, pictures)` places `Picture`s over the cells with kitty, iTerm2 or sixel, cut at the frame's edges, and removes them on leaving.
- **Output** (`output.py`). A `Frame` holds cells of one grapheme cluster and a `Style`; a wide character also takes the next cell. Every string is cleaned of control and reordering characters on the way in. `Screen` enters raw mode and the alternate screen, turns autowrap off, and switches on SGR mouse reporting, bracketed paste, focus events and, where detected, the kitty keyboard protocol (flags 1). It rewrites only the lines that changed, inside synchronized output where detected. It restores the terminal on leaving its `with` block; `attach(loop, ...)` adds `SIGTERM`, `SIGHUP` and `SIGINT` (end the loop), `SIGTSTP` and `SIGCONT` (leave, stop, re-enter and repaint) and `SIGWINCH`. Raw mode makes Ctrl+Z a key, for which the shell calls `suspend()`. The cursor takes a colour that shows on the cell under it (`OSC 12`: black on a light background, white on a dark one, the terminal's own on the terminal's background), and the terminal's cursor colour is restored on leaving (`OSC 112`). A cell reversed in the terminal's own colours (the address and find bars) is drawn unreversed under the cursor, since its background is the terminal's text colour, usually its cursor colour too; `cursor_color=False` turns this off, as do no colours and the Linux console. A terminal that takes no output for 5 seconds is given up on: unsent output is dropped, the terminal restored and `on_stall` called.
- **Input** (`input.py`). `KeyEvent`, `MouseEvent`, `PasteEvent`, `FocusEvent`, `ResizeEvent` and `Reply` (answers to queries). The decoder handles C0 controls, UTF-8, CSI and SS3 keys with xterm's modifiers, `modifyOtherKeys`, the kitty keyboard protocol, Alt as a leading Escape, SGR mouse, paste and focus. A lone Escape is told from a sequence by a 50 ms timeout. It keeps at most 64 bytes of a control sequence, 1 KiB of a control string and 1 MiB of a paste, and skips the rest.
- **Windows** (`input_windows.py`). Console modes through `SetConsoleMode` (virtual terminal output, raw input) and `ReadConsoleInputW` on a thread that posts to the loop. It imports everywhere and is tested with fake records; it has not run on Windows.
- **Capabilities** (`capabilities.py`). The colour depth comes from `NO_COLOR`, `COLORTERM` and `TERM`; the graphics protocol from the kitty graphics query, `TERM_PROGRAM`, `XTVERSION` and device attributes; the cell size from `CSI 16 t` or `TIOCGWINSZ`; synchronized output and the kitty keyboard protocol from their own queries. The background colour comes from `OSC 11 ; ?` (reply `rgb:R/G/B`, 1 to 4 hex digits, ending in ST or BEL), not asked behind tmux or screen or on the Linux console, with `COLORFGBG` as the fallback (the last number: 0 to 6 and 8 dark, 7 and 9 to 15 light); `Capabilities.background` is the triple and `dark` whether its relative luminance is under 0.5, both `None` when unknown. The queries end with device attributes, whose reply ends the wait; a silent terminal costs 0.5 s. `SIGTERM`, `SIGHUP` and `SIGINT` during the wait restore the terminal first. `color`, `images` and `render` override. Behind tmux or screen, and where no query can be sent (Windows), images default to character cells.
- **Widgets** (`widgets.py`): the address and find bar editor, the status line, the scrolled view with its scroll bar, the pop-up list and the help screen. Each takes events and draws into a frame, with no I/O of its own.

## The Wayland layer

`python -m fastenough.ui.wayland.demo [--seconds N]` opens a window with a pure-Python test pattern; it imports no engine module (`dom`, `css`, `renderer`, `driver`, `net`) and uses only the standard library.

- **Wire format and protocol tables** (`_protocol.py`, `_wire.py`, `_connection.py`). `tools/wayland_scanner.py` generates `_protocol.py` from the XML files in `tools/wayland-protocols/` (`wayland.xml`, `xdg-shell`, `viewporter`, `fractional-scale-v1`, `cursor-shape-v1`, `xdg-decoration-unstable-v1`). `Connection` runs on `EventLoop` (non-blocking reads/writes, partial message buffering, `SCM_RIGHTS` fd queuing across message boundaries, automatic closing of unclaimed fds), tracks client and server object IDs (`wl_display.delete_id`, `wl_display.error`), and validates every incoming message against the table.
- **Globals, SHM buffers, windows and scaling** (`_display.py`, `_shm.py`, `_window.py`). Required globals are `wl_compositor`, `wl_shm`, `xdg_wm_base` (with `ping`/`pong`) and `wl_seat`; optional globals are recorded with fallbacks. Shared-memory buffers live in `os.memfd_create` double-buffered pools, reused only after `wl_buffer.release`, using `ABGR8888` when offered or fast channel-swapped `ARGB8888` otherwise, with `damage_buffer` rectangles and `wl_surface.frame` throttling. `Window` handles `xdg_surface`/`xdg_toplevel` configure sequences (collapsing storms and zero-size hints), `set_window_geometry` and input regions for transparent shadow/resize margins, interactive `move`/`resize`/`show_window_menu`, maximize/minimize/fullscreen, and fractional scaling via `wp_fractional_scale_v1` + `wp_viewporter` (falling back to integer `wl_output` scale).
- **Pointer and cursors** (`_seat.py`, `_cursor.py`). Accumulates pointer `enter`, `leave`, `motion`, `button`, `axis`/`axis_value120`/`axis_discrete`/`axis_source`/`axis_stop` into one `PointerFrame` at `wl_pointer.frame`. Sets cursors via `wp_cursor_shape_device_v1` when offered, or reads Xcursor theme files (`XCURSOR_THEME`, `XCURSOR_SIZE`, `Inherits`) scaled with the window onto a cursor surface, with a built-in fallback arrow when no theme is found.
- **Keyboard and XKB parser** (`_seat.py`, `_xkb.py`, `data/keysyms.tsv.gz`). Maps `wl_keyboard` `xkb_v1` keymaps read-only, tracks focus, modifiers/group and `repeat_info` (repeating on `EventLoop` timers), and parses `xkb_keycodes`, `xkb_types` (`preserve`), `xkb_compatibility` virtual-modifier mappings and `xkb_symbols` (multi-group, per-group types, hex/named/`Uxxxx` keysyms, default group wrapping) with a keysym-to-Unicode table generated from `xkbcommon-keysyms.h` plus the `0x01000000 + cp` Unicode range.
- **Clipboard** (`_clipboard.py`, `Display.clipboard`). `wl_data_device_manager` is optional and bound at version 3. `set_text(text, serial)` offers a `wl_data_source` as `text/plain;charset=utf-8`, `UTF8_STRING`, `text/plain`, `TEXT` and `STRING` and makes it the selection. `serial` has to be that of the input event that asked: `Seat.input_serial` is the serial of the latest keyboard enter, key or pointer button event, and a compositor refuses a selection with an old one without saying so (up to 4 sources are kept until cancelled). `request_text(callback)` asks the selection's offer for the first of those types and calls `callback(text, cut)`. Every transfer is a non-blocking pipe on the `EventLoop`, so a window can read its own selection; each way is capped at 1 MiB (`MAX_CLIPBOARD`), at 16 transfers, and at 5 s to send or 2 s to receive, and its descriptor is closed on every path. Drag and drop offers are destroyed unread. A server uses the id of a destroyed offer again without a `delete_id`, which `Connection` allows for.

Known gaps in the Wayland layer:

- Primary selection, the middle click paste (`zwp_primary_selection_device_manager_v1`, whose XML is not in the repository).
- Drag and drop.
- No handoff to a clipboard manager: what was copied is this process's to give. GNOME keeps a copy of copied text, so it survives the window (tried on this machine's GNOME); on a compositor that does not, it is gone when the window closes.
- Text input / IME (`zwp_text_input_v3`).
- Dead keys and compose sequences (dead-key keysyms return their keysym with empty text).
- Server-side decorations negotiation (`zxdg_decoration_manager_v1` is probed/bound, not yet used on `Window`).

## Roadmap

The first version is a browser without JavaScript ([ADR 0043](../adr/0043-page-driver-and-front-ends.md)); scripts come with `webapi` after the JavaScript engine.

1. Below `ui`: `sandbox.lock` for Linux, `fastenough.driver` with hit testing in `renderer`, and the engine process with its messages (ADR 0021). Nothing opens a web page before the engine process exists.
2. `fastenough --dump`: text with link references, colours and character-cell images on terminals, and PNG screenshots.
3. ~~Terminal shell: address bar, status bar with loading progress, links, scrolling, history, forms, find, images through kitty, iTerm2 and sixel, and pixel mode.~~ Done.
4. Wayland shell: ~~the Wayland client, the XKB keymap, the HTML browser controls with GNOME's look, scaling, cursors, the clipboard~~ (done), desktop portals over D-Bus; then dead keys, compose and input methods.
5. X11 shell, sharing everything but the protocol layer with the Wayland shell.
6. Tabs, history and bookmarks pages, settings, JS engine selection.
7. macOS shell, then Windows shell (toolkit decided then).
8. Android shell.
9. Spin `ui` off into its own project depending on `fastenough`.

## Open questions

- **Windows toolkit.** Deferred until the Windows shell is started ([ADR 0009](../adr/0009-platform-shells-extras-and-discovery.md)): plain `ctypes` Win32 (no dependency) or WinUI through the `winrt` packages, among others. Android likely needs its own approach (for example Kivy or BeeWare/Toga).
- Settled by ADR 0043: the browser process runs one `selectors` loop and the engine work runs in the engine process; the page driver is `fastenough.driver`; the desktop shells' controls are HTML rendered by `fastenough`, while the terminal shell draws its own with the terminal layer.
- **Terminal page colors.** A page's background colors can clash with the terminal's own theme (a dark terminal showing a white page). ADR 0012 allows full colors, foreground only, or none; which one is the default is open.
- **Pixel mode scrolling.** On a 120x40 terminal with 9x18 cells, a step of one line writes about 4 KiB with kitty (105 KiB before) in much the same time (about 45 ms before, 40 to 65 ms after, from the key to the last byte), and 165 to 240 KiB with sixel, which writes every row that moved, in 40 to 90 ms (0.5 s before). A page down sends every row, about 0.1 to 0.2 s with kitty and 0.5 s with sixel, as before. Measured on a pseudo-terminal on 2026-12-27, not in a real terminal window.
