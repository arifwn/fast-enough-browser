# `fastenough.ui`

## Purpose

The standalone browser application. It wires every other module together into a usable browser and provides the platform-specific shell: windows, tabs, address bar, navigation, input handling and the event loop. It is started by the `fastenough.browser` launcher: `python -m fastenough.browser`, `python -m fastenough` or `feb` ([ADR 0008](../adr/0008-browser-launcher-module.md)).

Unlike the other modules, `ui` is allowed third-party and platform dependencies. To keep the core project dependency-free, it is expected to move into its own project eventually (see [ADR 0004](../adr/0004-single-distribution-with-extras.md)).

## Scope

In scope:

- Browser chrome: windows, tabs, address bar, back/forward/reload, status, basic settings.
- The page driver for interactive use: navigation lifecycle, scheduling script execution and microtasks, timers, re-layout and repaint, routing input (mouse, keyboard, touch, scrolling) into DOM events through `renderer` hit testing.
- Platform shells, each a thin adapter that implements a small shell interface:
  - Linux, macOS, Windows desktop shells.
  - Android shell.
  - A terminal shell (curses or plain ANSI) using the renderer's `TextBackend`. Since `curses` is in the standard library on Unix, this shell can be dependency-free.
- Settings, such as the JavaScript engine choice (`python`, `spidermonkey`, `v8`, when installed), the default page, and the shell to use.
- Shell selection: which shells to try on each platform, and loading the chosen one lazily. The command line itself (`feb [URL]`, `--shell`, later `--js-engine` and headless commands such as `screenshot`) is parsed by `fastenough.browser`, which then calls into `ui`.

Out of scope: anything another module owns. `ui` must not re-implement parsing, styling, layout or fetching.

## Dependencies

All `fastenough` modules, plus per-shell toolkits installed through extras, for example `fastenough[ui-sdl]` or `fastenough[ui-qt]`. Shells are imported lazily, only when selected, so a missing toolkit only affects the shell that needs it. No toolkit is required to import `fastenough.ui` itself.

## Shell selection

`ui.SHELLS` maps shell names to modules. `ui.default_shells(sys.platform)` gives the order to try:

| `sys.platform` | Shells tried |
| --- | --- |
| `linux` | `linux` (needs `DISPLAY` or `WAYLAND_DISPLAY`), then `terminal` |
| `darwin` | `macos`, then `terminal` |
| `win32`, `cygwin` | `windows`, then `terminal` |
| `android` | `android` |
| anything else | `terminal` (needs a TTY) |

`ui.select_shell(name=None)` returns the first shell whose `available()` is true, or the named shell if it is available, and raises `ShellUnavailableError` otherwise. Today each shell module provides only `available()` and `run(url) -> int`. That minimal interface grows into the sketch below.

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
    linux.py        Linux desktop shell
    macos.py        macOS desktop shell
    windows.py      Windows desktop shell
    android.py      Android shell
    terminal.py     curses / ANSI shell
```

Shells are named after the platform, not the toolkit. If one toolkit ends up covering several desktops, the platform shells can share an implementation module.

Command-line parsing lives in `fastenough/browser/`, not in `ui`.

## Current state

Shell selection exists (`ui/__init__.py`), and every shell module is a placeholder whose `run` prints that it is not implemented yet and returns 1.

## Roadmap

1. Terminal shell plus a minimal page driver: open a URL, render with `TextBackend`, follow links with the keyboard. It needs no third-party dependency and exercises the whole pipeline.
2. First graphical shell on Linux.
3. Tabs, history, settings, JS engine selection.
4. macOS and Windows shells (possibly the same toolkit as Linux).
5. Android shell.
6. Spin `ui` off into its own project depending on `fastenough`.

## Open questions

- **Toolkit choice.** `pygame-ce` (named in AGENTS.md as the intended candidate; good for drawing, minimal native widgets), `tkinter` (stdlib, available almost everywhere, limited drawing performance), Qt bindings (rich, heavy), or per-platform native bindings. A toolkit that covers Linux/macOS/Windows with one shell would reduce work. Android likely needs its own approach (for example Kivy or BeeWare/Toga).
- **Event loop.** Whether the page driver is built on `asyncio` with each shell integrating its toolkit loop, or the shell's loop drives the page with periodic ticks. This interacts with the sync/async question in [net.md](net.md).
- **Headless driver location.** The page driver is needed by headless screenshots too, which should not require `ui`. It may belong in a small module of its own (for example `fastenough.driver`; `fastenough.browser` is taken by the launcher) that `ui` builds on.
- Whether the chrome itself (address bar, tabs) is drawn with native widgets or rendered as HTML by `fastenough` itself.
