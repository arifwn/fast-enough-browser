"""``internalBinding('tty')``: terminal queries, window size, raw mode, and I/O."""

from __future__ import annotations

import atexit
import errno as errno_mod
import os
import re
import signal
import threading
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

from ..errors import throw_system_error

try:
    import termios
except ImportError:  # Windows
    termios = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_SURROGATE = re.compile("[\ud800-\udfff]")


def _text(value: str) -> str:
    if _SURROGATE.search(value) is None:
        return value
    return value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _stream_for_fd(runtime: Runtime, fd: int) -> Any:
    if fd == 0:
        return runtime.stdin
    if fd == 1:
        return runtime.stdout
    if fd == 2:
        return runtime.stderr
    return None


def _is_tty(runtime: Runtime, fd: int) -> bool:
    stream = _stream_for_fd(runtime, fd)
    if stream is not None:
        try:
            return bool(stream.isatty())
        except (AttributeError, OSError, ValueError):
            return False
    try:
        return os.isatty(fd)
    except (OSError, OverflowError, ValueError):
        return False


def _real_fd(runtime: Runtime, fd: int) -> int | None:
    stream = _stream_for_fd(runtime, fd)
    if stream is not None:
        try:
            if not stream.isatty():
                return None
            return int(stream.fileno())
        except (AttributeError, OSError, ValueError):
            return None
    try:
        return fd if os.isatty(fd) else None
    except (OSError, OverflowError, ValueError):
        return None


def _set_raw(fd: int, mode: list[Any]) -> None:
    """libuv's raw mode over the terminal's own ``mode``. Unlike
    ``tty.setraw`` it keeps output processing, so a line feed still returns
    the cursor to the first column.
    """
    iflag, oflag, cflag, lflag, ispeed, ospeed, chars = mode
    iflag &= ~(
        termios.BRKINT | termios.ICRNL | termios.INPCK | termios.ISTRIP | termios.IXON
    )
    oflag |= termios.ONLCR
    cflag |= termios.CS8
    lflag &= ~(termios.ECHO | termios.ICANON | termios.IEXTEN | termios.ISIG)
    chars = list(chars)
    chars[termios.VMIN], chars[termios.VTIME] = 1, 0
    raw = [iflag, oflag, cflag, lflag, ispeed, ospeed, chars]
    termios.tcsetattr(fd, termios.TCSANOW, raw)


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    pair = realm.evaluate_script("(cols, rows) => [cols, rows]")
    saved_modes: dict[int, list[Any]] = {}
    atexit_registered = False

    def on_terminate(number: int, frame: Any) -> None:
        # As Node: give the terminal back, then die of the signal.
        restore_all()
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)

    def watch_terminate(on: bool) -> None:
        """Handle SIGTERM while a terminal is raw, unless someone else does."""
        if threading.current_thread() is not threading.main_thread():
            return
        found, wanted = signal.SIG_DFL, on_terminate
        if not on:
            found, wanted = wanted, found
        if signal.getsignal(signal.SIGTERM) == found:
            signal.signal(signal.SIGTERM, wanted)

    def restore_all() -> None:
        if termios is None:
            saved_modes.clear()
            return
        for real_fd in list(saved_modes):
            orig = saved_modes.pop(real_fd, None)
            if orig is not None:
                try:
                    termios.tcsetattr(real_fd, termios.TCSANOW, orig)
                except (OSError, termios.error):
                    pass

    def isatty(fd: Any) -> bool:
        if not isinstance(fd, float):
            return False
        return _is_tty(runtime, int(fd))

    def get_window_size(fd: Any) -> js.Object:
        real_fd = _real_fd(runtime, int(fd))
        if real_fd is not None:
            try:
                size = os.get_terminal_size(real_fd)
                return realm.call(pair, None, float(size.columns), float(size.lines))
            except (OSError, ValueError):
                pass
        return realm.call(pair, None, 0.0, 0.0)

    def flush(fd: Any) -> None:
        stream = _stream_for_fd(runtime, int(fd))
        if stream is not None:
            try:
                stream.flush()
            except (OSError, ValueError):
                pass

    def write(fd: Any, text: Any) -> None:
        fd_i = int(fd)
        if fd_i in (1, 2):
            if fd_i == 2:
                flush(1)
            target = runtime.stdout if fd_i == 1 else runtime.stderr
            safe = _text(text)
            try:
                target.write(safe)
            except UnicodeEncodeError:
                encoding = getattr(target, "encoding", None) or "utf-8"
                target.write(safe.encode(encoding, "replace").decode(encoding))
            except BrokenPipeError:
                pass
            return
        data = _text(text).encode("utf-8", "replace")
        try:
            pos = 0
            while pos < len(data):
                n = os.write(fd_i, data[pos:])
                if n <= 0:
                    break
                pos += n
        except OSError as err:
            throw_system_error(runtime, err, "write")

    def set_raw_mode(fd: Any, mode: Any) -> float:
        nonlocal atexit_registered
        if termios is None:
            return 0.0
        real_fd = _real_fd(runtime, int(fd))
        if real_fd is None:
            return float(errno_mod.EBADF)
        mode_i = int(mode)
        if mode_i == 0:
            orig = saved_modes.pop(real_fd, None)
            if orig is not None:
                try:
                    termios.tcsetattr(real_fd, termios.TCSANOW, orig)
                except termios.error as err:
                    code = err.args[0] if err.args else errno_mod.EINVAL
                    return float(code)
                if not saved_modes:
                    watch_terminate(False)
            return 0.0

        if real_fd not in saved_modes:
            try:
                saved_modes[real_fd] = termios.tcgetattr(real_fd)
            except termios.error as err:
                code = err.args[0] if err.args else errno_mod.EINVAL
                return float(code)
            if not atexit_registered:
                atexit.register(restore_all)
                atexit_registered = True
            watch_terminate(True)
        try:
            _set_raw(real_fd, saved_modes[real_fd])
        except termios.error as err:
            code = err.args[0] if err.args else errno_mod.EINVAL
            return float(code)
        return 0.0

    for name, fn, length in (
        ("isatty", isatty, 1),
        ("getWindowSize", get_window_size, 1),
        ("write", write, 2),
        ("flush", flush, 1),
        ("setRawMode", set_raw_mode, 2),
        ("restoreAll", restore_all, 0),
    ):
        binding.set(name, realm.host_function(fn, name, length))
    return binding
