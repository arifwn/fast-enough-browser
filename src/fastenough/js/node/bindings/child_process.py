"""``internalBinding('child_process')``: synchronous and asynchronous subprocesses."""

from __future__ import annotations

import codecs
import errno as errno_mod
import itertools
import os
import selectors
import signal as signal_mod
import socket
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

from .stream_wrap import write_at_once

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]


class _Child:
    """One asynchronous child that has not been seen to end."""

    def __init__(self, proc: subprocess.Popen[bytes], on_exit: Any) -> None:
        self.proc = proc
        self.on_exit = on_exit
        self.watch: Any = None  # an IoHandle of a pidfd, or a JobHandle
        self.pidfd = -1
        #: Inherited streams that are not descriptors: pipe: (stream, watch,
        #: decoder).
        self.forwards: dict[int, tuple[Any, Any, Any]] = {}

    def close_watch(self) -> None:
        if self.pidfd >= 0:
            self.watch.close()
            os.close(self.pidfd)
            self.pidfd = -1


def _popen(
    file: str, argv: list[str], fds: dict[int, int], **options: Any
) -> subprocess.Popen[bytes]:
    """``Popen`` with ``fds`` (child's number: ours) as the child's
    descriptors; ``file`` is searched for as ``argv[0]`` would be.

    ``Popen`` places only 0, 1 and 2. Higher ones are put there by a
    ``preexec_fn`` that only calls ``dup2``, from copies numbered out of the
    way, with every number below them taken so that the pipe ``Popen``
    reports a failed ``exec`` through cannot land on one.
    """
    targets = sorted(number for number in fds if number >= 3)
    if not targets:
        return subprocess.Popen(
            argv,
            executable=file,
            stdin=fds.get(0),
            stdout=fds.get(1),
            stderr=fds.get(2),
            **options,
        )
    import fcntl

    temporary: list[int] = []
    try:
        lowest = max(100, targets[-1] + 1)
        copies = []
        for number in targets:
            copy = fcntl.fcntl(fds[number], fcntl.F_DUPFD_CLOEXEC, lowest)
            temporary.append(copy)
            copies.append((copy, number))
        while True:
            temporary.append(os.open(os.devnull, os.O_RDONLY))
            if temporary[-1] > targets[-1]:
                break

        def place() -> None:
            for copy, number in copies:
                os.dup2(copy, number)

        return subprocess.Popen(
            argv,
            executable=file,
            stdin=fds.get(0),
            stdout=fds.get(1),
            stderr=fds.get(2),
            pass_fds=targets,
            preexec_fn=place,  # noqa: PLW1509 (see the docstring)
            **options,
        )
    finally:
        for fd in temporary:
            os.close(fd)


def _signal_number(raw: Any) -> int | None:
    if raw is None or raw is js.Undefined or raw is js.Null:
        return int(signal_mod.SIGTERM)
    if isinstance(raw, (int, float)):
        num = int(raw)
        try:
            signal_mod.Signals(num)
            return num
        except ValueError:
            return None
    if isinstance(raw, str):
        val = getattr(signal_mod, raw, None)
        if isinstance(val, signal_mod.Signals) or (
            isinstance(val, int) and raw.startswith("SIG")
        ):
            return int(val)
    return None


def _signal_name(sig_num: int) -> str:
    try:
        return signal_mod.Signals(sig_num).name
    except ValueError:
        return f"SIG{sig_num}"


def _stdio_spec(
    kind: str,
    stream: Any,
    *,
    is_stdin: bool,
    has_input: bool,
) -> tuple[int | Any, bool]:
    """Return ``(popen_arg, emulated_inherit)``."""
    if is_stdin and has_input:
        return subprocess.PIPE, False
    if kind == "ignore":
        return subprocess.DEVNULL, False
    if kind == "pipe":
        return subprocess.PIPE, False
    # 'inherit': reuse real fd if the runtime stream has one, else capture.
    if is_stdin:
        if stream is sys.stdin:
            return None, False
        try:
            stream.fileno()
            return stream, False
        except (AttributeError, OSError, ValueError):
            return subprocess.DEVNULL, False
    if stream is sys.stdout or stream is sys.stderr:
        return None, False
    try:
        stream.fileno()
        return stream, False
    except (AttributeError, OSError, ValueError):
        return subprocess.PIPE, True


def _kill_proc(proc: subprocess.Popen[bytes], sig_num: int) -> None:
    try:
        proc.send_signal(sig_num)
    except OSError:
        pass


def _communicate_with_limits(
    proc: subprocess.Popen[bytes],
    input_bytes: bytes | None,
    timeout_ms: float | None,
    max_buffer: float | None,
    kill_sig: int,
    *,
    combined_limit: bool,
) -> tuple[int, bytes, bytes, bool, str | None]:
    """Run ``proc`` to completion while enforcing ``timeout_ms`` and ``max_buffer``.

    Returns ``(returncode, stdout_bytes, stderr_bytes, timed_out, maxbuf_which)``.
    """
    deadline = (
        time.monotonic() + (timeout_ms / 1000.0)
        if timeout_ms is not None and timeout_ms > 0
        else None
    )
    limit = (
        None if max_buffer is None or max_buffer == float("inf") else int(max_buffer)
    )

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    out_len = 0
    err_len = 0
    timed_out = False
    maxbuf_which: str | None = None

    stdin_pipe = proc.stdin
    stdout_pipe = proc.stdout
    stderr_pipe = proc.stderr

    if stdin_pipe is not None and not input_bytes:
        try:
            stdin_pipe.close()
        except OSError:
            pass
        stdin_pipe = None

    sel = selectors.DefaultSelector()
    in_pos = 0
    try:
        if stdin_pipe is not None and input_bytes:
            os.set_blocking(stdin_pipe.fileno(), False)
            sel.register(stdin_pipe, selectors.EVENT_WRITE, "stdin")
        if stdout_pipe is not None:
            os.set_blocking(stdout_pipe.fileno(), False)
            sel.register(stdout_pipe, selectors.EVENT_READ, "stdout")
        if stderr_pipe is not None:
            os.set_blocking(stderr_pipe.fileno(), False)
            sel.register(stderr_pipe, selectors.EVENT_READ, "stderr")

        while sel.get_map():
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    _kill_proc(proc, kill_sig)
                    break
            else:
                remaining = None

            ready = sel.select(remaining)
            if not ready and deadline is not None:
                timed_out = True
                _kill_proc(proc, kill_sig)
                break

            stop = False
            for key, _ in ready:
                tag = key.data
                fobj = key.fileobj
                if tag == "stdin":
                    assert input_bytes is not None
                    assert stdin_pipe is not None
                    try:
                        written = os.write(stdin_pipe.fileno(), input_bytes[in_pos:])
                        in_pos += written
                        if in_pos >= len(input_bytes):
                            sel.unregister(stdin_pipe)
                            stdin_pipe.close()
                            stdin_pipe = None
                    except BlockingIOError:
                        pass
                    except OSError:
                        sel.unregister(stdin_pipe)
                        try:
                            stdin_pipe.close()
                        except OSError:
                            pass
                        stdin_pipe = None
                    continue

                try:
                    chunk = os.read(fobj.fileno(), 65536)  # type: ignore[union-attr]
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""

                if not chunk:
                    sel.unregister(fobj)
                    try:
                        fobj.close()  # type: ignore[union-attr]
                    except OSError:
                        pass
                    if tag == "stdout":
                        stdout_pipe = None
                    else:
                        stderr_pipe = None
                    continue

                if tag == "stdout":
                    out_chunks.append(chunk)
                    out_len += len(chunk)
                else:
                    err_chunks.append(chunk)
                    err_len += len(chunk)

                if limit is not None:
                    if combined_limit:
                        if out_len + err_len > limit:
                            maxbuf_which = "ENOBUFS"
                            _kill_proc(proc, kill_sig)
                            stop = True
                            break
                    else:
                        cur = out_len if tag == "stdout" else err_len
                        if cur > limit:
                            maxbuf_which = tag
                            _kill_proc(proc, kill_sig)
                            stop = True
                            break
            if stop:
                break

        # If no pipes were watched, still enforce timeout on proc.wait().
        if timed_out or maxbuf_which is not None:
            try:
                rc = proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                _kill_proc(proc, signal_mod.SIGKILL)
                rc = proc.wait()
        elif deadline is not None:
            remaining = max(0.0, deadline - time.monotonic())
            try:
                rc = proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_proc(proc, kill_sig)
                try:
                    rc = proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    _kill_proc(proc, signal_mod.SIGKILL)
                    rc = proc.wait()
        else:
            rc = proc.wait()
    finally:
        for key in list(sel.get_map().values()):
            try:
                sel.unregister(key.fileobj)
            except (KeyError, ValueError, OSError):
                pass
            try:
                key.fileobj.close()  # type: ignore[union-attr]
            except OSError:
                pass
        sel.close()

    stdout_bytes = b"".join(out_chunks)
    stderr_bytes = b"".join(err_chunks)
    if not combined_limit and limit is not None:
        if maxbuf_which == "stdout" and len(stdout_bytes) > limit:
            stdout_bytes = stdout_bytes[:limit]
        elif maxbuf_which == "stderr" and len(stderr_bytes) > limit:
            stderr_bytes = stderr_bytes[:limit]
    return rc, stdout_bytes, stderr_bytes, timed_out, maxbuf_which


def _spawn_error_object(
    runtime: Any,
    errno_val: int,
    syscall: str,
    path: str,
    args: list[str],
) -> js.Object:
    code = errno_mod.errorcode.get(errno_val, "UNKNOWN")
    msg = f"{syscall} {code}"
    realm = runtime.realm
    err_obj = runtime.error_constructor.construct(msg)
    err_obj.set("errno", float(-errno_val))
    err_obj.set("code", code)
    err_obj.set("syscall", syscall)
    err_obj.set("path", path)
    arr = realm.evaluate_script("[]")
    push = arr.get("push")
    for item in args:
        realm.call(push, arr, item)
    err_obj.set("spawnargs", arr)
    return err_obj


def _build_command(file: str, args: list[str], shell: bool | str) -> list[str]:
    if shell:
        shell_exe = shell if isinstance(shell, str) else "/bin/sh"
        if os.name == "nt" and not isinstance(shell, str):
            shell_exe = os.environ.get("COMSPEC", "cmd.exe")
        cmd_str = " ".join([file, *args]) if args else file
        return [shell_exe, "-c", cmd_str]
    return [file, *args]


def _extract_env(runtime: Runtime, raw_env: Any) -> dict[str, str]:
    if raw_env is None or raw_env is js.Undefined or raw_env is js.Null:
        return dict(runtime.env)
    # Plain dict extraction via Object.keys in JS is passed as array of [k, v].
    out: dict[str, str] = {}
    length = int(raw_env.get("length"))
    for i in range(length):
        pair = raw_env.get(str(i))
        out[str(pair.get("0"))] = str(pair.get("1"))
    return out


def _extract_str_list(raw: Any) -> list[str]:
    length = int(raw.get("length"))
    return [str(raw.get(str(i))) for i in range(length)]


def _write_inherited(stream: Any, data: bytes) -> None:
    if not data:
        return
    stream.write(data.decode("utf-8", "replace"))
    stream.flush()


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    loop = runtime.loop
    binding: Any = realm.evaluate_script("({})")

    next_id = itertools.count(1)

    def validate_signal(raw: Any) -> float:
        num = _signal_number(raw)
        if num is None:
            return -1.0
        return float(num)

    def spawn_sync(
        file: Any,
        raw_args: Any,
        cwd: Any,
        raw_env: Any,
        raw_input: Any,
        raw_stdio: Any,
        shell: Any,
        timeout: Any,
        max_buffer: Any,
        kill_sig: Any,
    ) -> js.Object:
        file_s = str(file)
        args = _extract_str_list(raw_args)
        work_cwd = (
            os.path.join(runtime.cwd, str(cwd))
            if cwd is not None and cwd is not js.Undefined and cwd is not js.Null
            else runtime.cwd
        )
        env = _extract_env(runtime, raw_env)
        input_bytes = (
            bytes(realm.buffer_view(raw_input))
            if raw_input is not None
            and raw_input is not js.Undefined
            and raw_input is not js.Null
            else None
        )
        stdio_list = _extract_str_list(raw_stdio)
        shell_val: bool | str = str(shell) if isinstance(shell, str) else bool(shell)
        timeout_ms = (
            float(timeout)
            if timeout is not None
            and timeout is not js.Undefined
            and timeout is not js.Null
            else None
        )
        max_buf = (
            float(max_buffer)
            if max_buffer is not None
            and max_buffer is not js.Undefined
            and max_buffer is not js.Null
            else None
        )
        sig_num = int(kill_sig)

        in_spec, _ = _stdio_spec(
            stdio_list[0],
            runtime.stdin,
            is_stdin=True,
            has_input=input_bytes is not None,
        )
        out_spec, out_inherit_emu = _stdio_spec(
            stdio_list[1], runtime.stdout, is_stdin=False, has_input=False
        )
        err_spec, err_inherit_emu = _stdio_spec(
            stdio_list[2], runtime.stderr, is_stdin=False, has_input=False
        )

        cmd_args = _build_command(file_s, args, shell_val)
        result = realm.evaluate_script("({})")
        try:
            proc = subprocess.Popen(
                cmd_args,
                stdin=in_spec,
                stdout=out_spec,
                stderr=err_spec,
                cwd=work_cwd,
                env=env,
            )
        except OSError as err:
            eno = err.errno or errno_mod.ENOENT
            result.set(
                "error",
                _spawn_error_object(runtime, eno, f"spawnSync {file_s}", file_s, args),
            )
            result.set("status", js.Null)
            result.set("signal", js.Null)
            result.set("output", js.Null)
            result.set("pid", 0.0)
            return result

        rc, out_b, err_b, timed_out, maxbuf_which = _communicate_with_limits(
            proc,
            input_bytes,
            timeout_ms,
            max_buf,
            sig_num,
            combined_limit=True,
        )

        if out_inherit_emu:
            _write_inherited(runtime.stdout, out_b)
        if err_inherit_emu:
            _write_inherited(runtime.stderr, err_b)

        stdout_val: Any = (
            realm.create_array_buffer(out_b) if stdio_list[1] == "pipe" else js.Null
        )
        stderr_val: Any = (
            realm.create_array_buffer(err_b) if stdio_list[2] == "pipe" else js.Null
        )

        if timed_out:
            result.set(
                "error",
                _spawn_error_object(
                    runtime,
                    errno_mod.ETIMEDOUT,
                    f"spawnSync {file_s}",
                    file_s,
                    args,
                ),
            )
        elif maxbuf_which is not None:
            result.set(
                "error",
                _spawn_error_object(
                    runtime,
                    errno_mod.ENOBUFS,
                    f"spawnSync {file_s}",
                    file_s,
                    args,
                ),
            )

        if rc >= 0:
            result.set("status", float(rc))
            result.set("signal", js.Null)
        else:
            result.set("status", js.Null)
            result.set("signal", _signal_name(-rc))

        output_arr = realm.evaluate_script("[null, null, null]")
        output_arr.set("1", stdout_val)
        output_arr.set("2", stderr_val)
        result.set("output", output_arr)
        result.set("pid", float(proc.pid))
        result.set("stdout", stdout_val)
        result.set("stderr", stderr_val)
        return result

    # Asynchronous children (js-node-pipes) ---------------------------------

    children: dict[int, _Child] = {}

    def run_stream(fd: int) -> int | None:
        stream = (runtime.stdin, runtime.stdout, runtime.stderr)[fd]
        try:
            return int(stream.fileno())
        except (AttributeError, OSError, ValueError):
            return None

    def forward(child: _Child) -> None:
        """Write what an inherited stream without a descriptor was sent."""
        for fd, entry in list(child.forwards.items()):
            stream, watch, decoder = entry
            while True:
                try:
                    data = os.read(fd, 65536)
                except BlockingIOError:
                    break
                except OSError:
                    data = b""
                # A character may arrive in two pieces.
                text = decoder.decode(data, final=not data)
                if text:
                    stream.write(text)
                    stream.flush()
                if not data:
                    del child.forwards[fd]
                    watch.close()
                    os.close(fd)
                    break

    def exited(handle: int, returncode: int) -> None:
        child = children.pop(handle)
        child.close_watch()
        forward(child)
        if returncode >= 0:
            realm.call(child.on_exit, None, float(returncode), js.Null)
        else:
            realm.call(child.on_exit, None, js.Null, _signal_name(-returncode))

    def watch_exit(handle: int, child: _Child) -> None:
        proc = child.proc
        try:
            pidfd = os.pidfd_open(proc.pid)
        except (AttributeError, OSError):
            job = loop.start_job(lambda result, _error: exited(handle, result))
            child.watch = job
            threading.Thread(
                target=lambda: job.complete(proc.wait()),
                name="child-process-waiter",
                daemon=True,
            ).start()
            return
        child.pidfd = pidfd
        child.watch = loop.add_io(
            pidfd, selectors.EVENT_READ, lambda _mask: exited(handle, proc.wait())
        )

    def spawn(
        file: Any,
        raw_argv: Any,
        cwd: Any,
        raw_env: Any,
        raw_stdio: Any,
        detached: Any,
        uid: Any,
        gid: Any,
        on_exit: Any,
    ) -> js.Object:
        """Start a child. ``stdio`` entries are ``"pipe"``, ``"ignore"``,
        ``"ipc"`` or a descriptor of this process (0, 1 and 2: the program's
        streams). The result has ``handle``, ``pid`` and ``fds`` (this end of
        each pipe, else -1), and ``errno`` and ``code`` if nothing started.
        """
        write_at_once(runtime)
        argv = _extract_str_list(raw_argv)
        env = _extract_env(runtime, raw_env)
        # A channel this process was given and has not taken up yet.
        if not isinstance(raw_env, js.Object):
            env.pop("NODE_CHANNEL_FD", None)
        work_cwd = (
            os.path.join(runtime.cwd, str(cwd)) if isinstance(cwd, str) else runtime.cwd
        )
        specs = [raw_stdio.get(str(i)) for i in range(int(raw_stdio.get("length")))]
        mine = [-1] * len(specs)
        theirs: dict[int, int] = {}  # child's number: descriptor to give it
        close_after: list[int] = []
        forwards: list[tuple[int, Any]] = []
        devnull = None
        result = realm.evaluate_script("({})")
        try:
            for index, spec in enumerate(specs):
                if spec in ("pipe", "ipc"):
                    if index >= 3 or spec == "ipc":  # both ways
                        pair = socket.socketpair()
                        ends = pair[0].detach(), pair[1].detach()
                        mine[index], theirs[index] = ends
                    elif index == 0:
                        theirs[index], mine[index] = os.pipe()
                    else:
                        mine[index], theirs[index] = os.pipe()
                    close_after.append(theirs[index])
                    if spec == "ipc":
                        env["NODE_CHANNEL_FD"] = str(index)
                        env["NODE_CHANNEL_SERIALIZATION_MODE"] = "json"
                    continue
                if spec == "ignore":
                    if index < 3:
                        theirs[index] = subprocess.DEVNULL
                    continue
                number = int(spec)
                if number in (0, 1, 2):
                    real = run_stream(number)
                    if real is None:
                        if number == 0:
                            if devnull is None:
                                devnull = os.open(os.devnull, os.O_RDWR)
                                close_after.append(devnull)
                            real = devnull
                        else:
                            read, real = os.pipe()
                            close_after.append(real)
                            stream = runtime.stdout if number == 1 else runtime.stderr
                            forwards.append((read, stream))
                    else:
                        # As libuv: a child expects its streams to block.
                        os.set_blocking(real, True)
                    number = real
                else:
                    os.set_blocking(number, True)
                theirs[index] = number
            proc = _popen(
                str(file),
                argv,
                theirs,
                cwd=work_cwd,
                env=env,
                start_new_session=detached is True,
                user=int(uid) if isinstance(uid, float) else None,
                group=int(gid) if isinstance(gid, float) else None,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            number = getattr(error, "errno", None) or errno_mod.EINVAL
            result.set("errno", float(-number))
            result.set("code", errno_mod.errorcode.get(number, "UNKNOWN"))
            proc = None
        finally:
            for fd in close_after:
                os.close(fd)
        fds = realm.evaluate_script("[]")
        push = fds.get("push")
        for fd in mine:
            realm.call(push, fds, float(fd))
        result.set("fds", fds)
        if proc is None:
            for fd, _ in forwards:
                os.close(fd)
            return result
        handle = next(next_id)
        child = children[handle] = _Child(proc, on_exit)
        for fd, stream in forwards:
            os.set_blocking(fd, False)
            watch = loop.add_io(
                fd, selectors.EVENT_READ, lambda _m, c=child: forward(c)
            )
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            child.forwards[fd] = (stream, watch, decoder)
        watch_exit(handle, child)
        result.set("handle", float(handle))
        result.set("pid", float(proc.pid))
        return result

    def kill_process(handle: Any, raw_sig: Any) -> float:
        """0, or the negative errno."""
        child = children.get(int(handle))
        if child is None or child.proc.returncode is not None:
            return float(-errno_mod.ESRCH)
        try:
            os.kill(child.proc.pid, int(raw_sig))
        except OSError as error:
            return float(-(error.errno or errno_mod.EINVAL))
        return 0.0

    def set_ref(handle: Any, ref: Any) -> None:
        child = children.get(int(handle))
        if child is None:
            return
        if ref:
            child.watch.ref()
        else:
            child.watch.unref()

    def close_fd(fd: Any) -> None:
        os.close(int(fd))

    for name, fn, arity in (
        ("validateSignal", validate_signal, 1),
        ("spawnSync", spawn_sync, 10),
        ("spawn", spawn, 9),
        ("closeFd", close_fd, 1),
        ("killProcess", kill_process, 2),
        ("setRef", set_ref, 2),
    ):
        binding.set(name, realm.host_function(fn, name, arity))
    return binding
