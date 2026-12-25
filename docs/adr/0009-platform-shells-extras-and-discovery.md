# 0009. Platform shells, extras and shell discovery

- Status: Accepted
- Date: 2026-11-30
- Amends: [0004](0004-single-distribution-with-extras.md) (names of the `ui` extras), [0008](0008-browser-launcher-module.md) (shell interface and selection)
- Amended by: [0043](0043-page-driver-and-front-ends.md) (the `gnome` shell and extra are replaced by the pure Python `wayland` shell, followed by a pure Python `x11` shell; Linux tries `wayland`, `x11`, then `terminal`)

## Context

`pip install fastenough` alone must give a working browser, in text mode at least ([ADR 0010](0010-stdlib-terminal-shell.md)). A native desktop UI should be one extra away, for example `pip install fastenough[gnome]`, and `python -m fastenough.browser` should then pick it up without configuration, falling back to the terminal when it cannot run.

Four things in the earlier design get in the way:

- Extras can only add dependencies, not code. Either the shell code ships in the base package and the extra brings its toolkit, or the extra pulls in a separate distribution that holds the shell.
- ADR 0008 lists shells in a hard-coded `ui.SHELLS` table, so a shell from another distribution (a KDE shell, or a shell split out of this package later) cannot plug in.
- Shells were named after the operating system (`linux`), while extras in ADR 0004 were named after toolkits (`ui-sdl`, `ui-qt`). Neither names what the user installs and gets. "Linux" does not identify one shell: a GTK shell fits GNOME, a KDE user would want Qt.
- `available() -> bool` only answers yes or no before starting. It cannot tell the user what to install, and some failures only show at startup (a `DISPLAY` that refuses connections, a toolkit that fails to initialize).

## Decision

1. **Names.** A shell is named after the desktop or toolkit it targets, and its extra and its `--shell` value use the same name:

   | Shell | Extra | Toolkit |
   | --- | --- | --- |
   | `gnome` | `fastenough[gnome]` | GTK 4 through PyGObject |
   | `macos` | `fastenough[macos]` | AppKit through PyObjC (`pyobjc-framework-Cocoa`) |
   | `windows` | not decided | not decided, see below |
   | `android` | none yet | not decided |
   | `terminal` | none, part of the base install | stdlib only ([ADR 0010](0010-stdlib-terminal-shell.md)) |

   The `linux` shell is renamed `gnome`. JS engine extras keep the names from ADR 0004.

2. **Shell code ships in the base package** under `fastenough.ui.shells`; extras bring only toolkits. This stays within ADR 0004.

3. **Discovery through entry points.** Shells are registered in the `fastenough.shells` entry point group (shell name -> module), including the built-in ones, which `pyproject.toml` registers. `ui.installed_shells()` reads the group. Moving a shell into its own distribution later, or adding a third-party shell, only means registering the entry point from that distribution. When two distributions register the same name, the first one found wins.

4. **Two-stage shell contract**, replacing `available()`:
   - `probe() -> str | None` is a cheap check, returning `None` if the shell can run and otherwise a reason for the user. A missing toolkit's reason names the extra to install, for example `PyGObject is not installed (pip install fastenough[gnome])`.
   - `run(url) -> int` may raise `ui.ShellStartupError` before it enters the toolkit's event loop. After the event loop starts there is no fallback.

5. **Selection.** `ui.launch(url, name=None)` tries the default shells for `sys.platform` in order (`gnome`, `terminal` on Linux; `macos`, `terminal` on macOS; `windows`, `terminal` on Windows; `android` on Android; `terminal` elsewhere). It skips shells whose probe fails and falls back, with a logged warning, when one raises `ShellStartupError`. A shell named with `--shell` is tried alone, with no fallback. If nothing can run, `ShellUnavailableError` lists every shell tried with its reason. Shells outside the platform list (third-party ones) are used only when named, until settings let users choose a default.

6. **Diagnostics.** `fastenough --list-shells` probes every shell, the platform defaults first in the order they are tried, and prints each one's reason or `ok`.

7. **Windows is deferred.** The `windows` shell keeps a platform-only probe and no extra until its toolkit is chosen. Options include plain `ctypes` Win32 (no dependency, so possibly an empty extra) or WinUI through the `winrt` packages. Windows is expected to be the last desktop platform implemented.

## Consequences

- `pip install fastenough[gnome]` followed by `fastenough` uses the GNOME shell on a desktop session and the terminal over SSH, with no configuration.
- Users see why a shell was skipped and what to install, both on failure and through `--list-shells`.
- pip cannot install GTK itself, and PyGObject often builds from source against system headers (`gobject-introspection`, `cairo`). The `gnome` extra can fail to install, or install and then report "GTK 4 is not installed". The probe makes the second case readable; the first needs documentation.
- Entry points are only visible once the package is installed. After changing them in `pyproject.toml`, re-run `pip install -e .`.
- Startup reads entry point metadata through `importlib.metadata`, which costs a few milliseconds.
- `ui.SHELLS`, `ui.select_shell` and the `available()` function are gone. The shell interface is still provisional: `run` will take the application object once `ui.app` exists (ADR 0008).
