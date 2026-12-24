# 0010. Standard library terminal shell

- Status: Accepted
- Date: 2026-11-30
- Amended by: [0043](0043-page-driver-and-front-ends.md) (the first version's features and keys, the shared navigator and engine process)

## Context

The base install (`pip install fastenough`, no extras) must be a usable browser: a text-mode browser like lynx, but with a modern TUI (mouse, colors, an address bar and status line, resizing). [ADR 0002](0002-pure-python-and-dependency-policy.md) allows third-party dependencies in `ui` shells only behind extras, so the terminal shell, which is part of the base install, has to be standard library only.

That excludes TUI frameworks such as Textual, which bring rich, markdown-it, pygments and more. The standard library's `curses` was the earlier plan ([modules/ui.md](../modules/ui.md)), but CPython on Windows does not include it (it needs the third-party `windows-curses`), and its API predates the terminal features that make a TUI feel modern.

## Decision

1. The terminal shell is built on a small terminal layer of our own in `fastenough.ui`, without `curses` or third-party packages.
2. **Output** uses VT/ANSI escape sequences, which every current terminal supports, including the Windows console from Windows 10 once virtual terminal processing is enabled through `ctypes` (`SetConsoleMode`). It uses the alternate screen, truecolor with a fallback to 256 and 16 colors, SGR mouse reporting (mode 1006), bracketed paste and synchronized output where available.
3. **Input** has two backends behind one interface producing key, mouse, paste and resize events:
   - POSIX: `termios`, `tty`, `select` and `SIGWINCH`.
   - Windows: `ReadConsoleInputW` through `ctypes`, which reports keys, mouse and resize.
4. A thin widget layer on top provides the chrome (address bar, status line, scrollable page view, link focus). The page itself comes from the renderer's text backend, which works from the layout tree ([ADR 0006](0006-renderer-display-list-and-output-backends.md)).
5. Optional later: inline images through the kitty or sixel graphics protocols, using the renderer's pure Python raster backend and PNG encoder, enabled only when the terminal reports support.

## Consequences

- The terminal shell runs wherever CPython runs on a terminal, Windows included, with nothing beyond `pip install fastenough`.
- We write and maintain terminal handling a framework would otherwise provide: escape sequence parsing, key decoding differences between terminals, a Windows input backend, screen diffing. The scope is bounded, and the widget set stays small because the page view does most of the work.
- Terminal capability detection is imperfect. Features beyond basic VT (truecolor, graphics protocols, synchronized output) are detected or opt-in, and the shell must stay usable without them.
- Piped or non-interactive use (no TTY) is not covered by this shell. A lynx-style `--dump` mode that prints the rendered page as text is planned for that case.
