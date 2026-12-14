# `fastenough.ui`

## Purpose

The standalone browser application. It wires every other module together into a usable browser and provides the platform-specific shell: windows, tabs, address bar, navigation, input handling and the event loop. It is started by the `fastenough.browser` launcher: `python -m fastenough.browser`, `python -m fastenough` or `feb` ([ADR 0008](../adr/0008-browser-launcher-module.md)).

Unlike the other modules, `ui` is allowed third-party and platform dependencies. To keep the core project dependency-free, it is expected to move into its own project eventually (see [ADR 0004](../adr/0004-single-distribution-with-extras.md)).

## Scope

In scope:

- Browser chrome: windows, tabs, address bar, back/forward/reload, status, basic settings.
- The page driver for interactive use: navigation lifecycle, scheduling script execution and microtasks, timers, re-layout and repaint, routing input (mouse, keyboard, touch, scrolling) into DOM events through `renderer` hit testing.
- Platform shells, each a thin adapter that implements a small shell interface:
  - Desktop shells named after the desktop or toolkit they target: `gnome` (GTK 4), `macos` (AppKit), `windows` (toolkit not decided).
  - Android shell.
  - The `terminal` shell, part of the base install: a modern TUI built on VT escape sequences with the standard library only, no `curses` (which Windows lacks) and no TUI framework ([ADR 0010](../adr/0010-stdlib-terminal-shell.md)). It has three output levels, picked from the terminal's detected capabilities and overridable by the user ([ADR 0012](../adr/0012-terminal-color-images-and-pixel-mode.md)):
    - **Text mode** (default): pages from the renderer's `TextBackend` with CSS colors and text attributes, reduced to the terminal's color depth (24-bit, 256, 16 or none; off with `NO_COLOR`).
    - **Character-cell images** in text mode: half blocks, quadrants, sextants, braille or ASCII, for terminals without a graphics protocol.
    - **Real images and pixel mode** on terminals with the kitty graphics protocol (kitty, Ghostty, WezTerm, Konsole), iTerm2 inline images (iTerm2, WezTerm) or sixel (foot, Windows Terminal, xterm): either real images inside the text layout, or the whole page rasterized by `RasterBackend` and shown as an image, so it looks as it would in a GUI shell, like viu does for single images. The encoders are our own, standard library only, and live in `renderer.terminal` ([ADR 0017](../adr/0017-terminal-output-in-renderer.md)).
- Settings, such as the JavaScript engine choice (`python`, `spidermonkey`, `v8`, when installed), the default page, and the shell to use.
- Shell discovery and selection: finding installed shells through entry points, which ones to try on each platform, and falling back when one cannot run ([ADR 0009](../adr/0009-platform-shells-extras-and-discovery.md)). The command line itself (`feb [URL]`, `--shell`, `--list-shells`, later `--js-engine` and headless commands such as `screenshot`) is parsed by `fastenough.browser`, which then calls into `ui`.

Out of scope: anything another module owns. `ui` must not re-implement parsing, styling, layout or fetching.

## Dependencies

All `fastenough` modules, plus per-shell toolkits installed through extras named after the shell: `fastenough[gnome]` (PyGObject), `fastenough[macos]` (PyObjC). The `windows` extra waits for a toolkit decision. Shells are imported lazily, only when probed, so a missing toolkit only affects the shell that needs it. No toolkit is required to import `fastenough.ui` itself, and the `terminal` shell needs none at all.

## Shell selection

Shells are registered in the `fastenough.shells` entry point group (shell name -> module), the built-in ones by `pyproject.toml`, so other distributions can add shells. `ui.installed_shells()` reads the group.

Each shell module provides:

- `probe() -> str | None`: `None` if the shell can run here, otherwise the reason it cannot. A missing toolkit's reason names the extra to install.
- `run(url) -> int`: start the browser. It raises `ui.ShellStartupError` if it fails before entering its event loop.

`ui.launch(url, name=None)` tries the shells for `sys.platform` in this order:

| `sys.platform` | Shells tried |
| --- | --- |
| `linux` | `gnome` (needs `DISPLAY` or `WAYLAND_DISPLAY`, PyGObject and GTK 4), then `terminal` |
| `darwin` | `macos` (needs PyObjC), then `terminal` |
| `win32`, `cygwin` | `windows`, then `terminal` |
| `android` | `android` |
| anything else | `terminal` (needs a TTY) |

It skips a shell whose probe fails and falls back, logging a warning, when `run` raises `ShellStartupError`. A shell named with `--shell` is tried alone. When nothing can run it raises `ShellUnavailableError` listing each shell with its reason. `ui.probe_shells()` backs `feb --list-shells`. Shells outside the platform list (for example a third-party KDE shell) are only used when named, until settings can choose a default.

## Loading progress

A slow page is acceptable, a page that is slow without saying why is not. Every shell, the terminal one included, has a status bar that names the current work and the resource it is for, so the user can see where the time goes:

| Work | What the status bar names |
| --- | --- |
| Fetching | the URL of the resource |
| Parsing a style sheet | the style sheet's URL, or that it is a `<style>` element of the page |
| Decoding an image | the image's URL |
| Running a script | the script's URL, or that it is an inline script |
| Parsing the document, computing styles, layout, painting | the page |

The engine side exists: `dom`, `css` and `renderer` take `progress=` and can be cancelled through it, and `utils.progress.ProgressLog` keeps the timings ([renderer.md](renderer.md), "Progress and cancellation"). The status bar itself comes with the terminal shell, and `net` and `js` still have to report. The support below `ui` was decided in [ADR 0020](../adr/0020-progress-reports-and-cancellation.md):

- The engine modules report when a piece of work starts and ends, through an optional callback the caller passes in. They never import `ui`, and reporting costs next to nothing when no callback is given.
- The start is reported before the work, so the status bar names the slow item while it is running, not after it has finished.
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
  driver.py         page driver: navigation, event loop integration, script scheduling
  input.py          common input event types
  shells/
    gnome.py        GNOME shell (GTK 4 through PyGObject)
    macos.py        macOS shell (AppKit through PyObjC)
    windows.py      Windows shell (toolkit not decided)
    android.py      Android shell
    terminal.py     terminal shell (VT escape sequences, stdlib only)
  term/             terminal layer for the terminal shell: output, POSIX and
                    Windows input backends, small widget set
    capabilities.py color depth, graphics protocol and cell pixel size
                    detection (environment and terminal queries), overrides
```

SGR output with color quantization (`TextGrid.to_ansi`) and the kitty, iTerm2 and sixel encoders live in `renderer` as pure functions ([ADR 0017](../adr/0017-terminal-output-in-renderer.md)); `term/` picks the depth and image method and writes their output to the terminal.

Shells are named after the desktop or toolkit they target, and their extras use the same name. Shells that share a toolkit can share an implementation module.

Command-line parsing lives in `fastenough/browser/`, not in `ui`.

## Current state

Shell discovery, probing and fallback exist (`ui/__init__.py`), as does `feb --list-shells`. Every shell module has a real `probe()`, but its `run` is a placeholder that prints that it is not implemented yet and returns 1.

## Roadmap

1. Terminal shell plus a minimal page driver: open a URL, render with `TextBackend`, follow links with the keyboard. It needs no third-party dependency and exercises the whole pipeline. It includes the status bar with loading progress (see "Loading progress"), and the engine callbacks behind it. A lynx-style `--dump` mode for non-interactive use comes with it. Colors and text attributes come with it too, with capability detection and the `--color` override.
   - 1a. Terminal images as character-cell art (half blocks first, then braille, quadrants, sextants, ASCII), with the `--images` override. Needs the renderer's image decoders.
   - 1b. Terminal graphics protocols: real images inside text mode through kitty, iTerm2 and sixel, then pixel mode (`--render=pixels`), which shows the rasterized page and maps mouse input to page pixels. Needs `RasterBackend` with readable text.
2. GNOME shell.
3. Tabs, history, settings, JS engine selection.
4. macOS shell, then Windows shell (toolkit decided then).
5. Android shell.
6. Spin `ui` off into its own project depending on `fastenough`.

## Open questions

- **Windows toolkit.** Deferred until the Windows shell is started ([ADR 0009](../adr/0009-platform-shells-extras-and-discovery.md)): plain `ctypes` Win32 (no dependency) or WinUI through the `winrt` packages, among others. Android likely needs its own approach (for example Kivy or BeeWare/Toga).
- **Event loop.** Whether the page driver is built on `asyncio` with each shell integrating its toolkit loop, or the shell's loop drives the page with periodic ticks. This interacts with the sync/async question in [net.md](net.md). Either way the status bar must keep updating during long engine work ("Loading progress"), so that work runs outside the shell's loop, in a sandboxed engine process ([ADR 0021](../adr/0021-sandboxed-engine-process.md)).
- **Headless driver location.** The page driver is needed by headless screenshots too, which should not require `ui`. It may belong in a small module of its own (for example `fastenough.driver`; `fastenough.browser` is taken by the launcher) that `ui` builds on.
- Whether the chrome itself (address bar, tabs) is drawn with native widgets or rendered as HTML by `fastenough` itself.
- **Terminal page colors.** A page's background colors can clash with the terminal's own theme (a dark terminal showing a white page). ADR 0012 allows full colors, foreground only, or none; which one is the default is open.
- **Pixel mode scrolling.** Whether to re-send the whole viewport on scroll, keep a taller rendered image and move its placement (kitty can display part of an image), or combine both. It depends on how fast the rasterizer turns out to be.
