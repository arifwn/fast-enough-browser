# `fastenough.ui`

## Purpose

The standalone browser application. It wires every other module together into a usable browser and provides the platform-specific shell: windows, tabs, address bar, navigation, input handling and the event loop. Running `feb` (or `python -m fastenough`) starts it.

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
- CLI entry point (`execute_from_command_line`): `feb [URL]`, `feb --shell=terminal`, `feb --js-engine=v8`, and headless commands such as `feb screenshot URL out.png` (or these move to a separate headless driver, see open questions).

Out of scope: anything another module owns. `ui` must not re-implement parsing, styling, layout or fetching.

## Dependencies

All `fastenough` modules, plus per-shell toolkits installed through extras, for example `fastenough[ui-sdl]` or `fastenough[ui-qt]`. Shells are imported lazily, only when selected, so a missing toolkit only affects the shell that needs it. No toolkit is required to import `fastenough.ui` itself.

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
  cli.py            argument parsing for feb
  input.py          common input event types
  shells/
    terminal.py     curses / ANSI shell
    sdl.py          pygame-ce based shell (candidate)
    tk.py           tkinter shell (candidate, stdlib)
    android.py      (future)
```

## Current state

Empty directory. The CLI prints "coming soon...".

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
- **Headless driver location.** The page driver is needed by headless screenshots too, which should not require `ui`. It may belong in a small module of its own (for example `fastenough.browser`) that `ui` builds on.
- Whether the chrome itself (address bar, tabs) is drawn with native widgets or rendered as HTML by `fastenough` itself.
