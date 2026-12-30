"""``internalBinding('fs')``: synchronous and thread-pool filesystem operations."""

from __future__ import annotations

import errno as errno_mod
import os
import queue
import secrets
import shutil
import stat as stat_mod
import threading
import weakref
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.js.node.errors import system_error, throw_system_error

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]

_COPYFILE_EXCL = 1
_COPYFILE_FICLONE = 2
_COPYFILE_FICLONE_FORCE = 4

_DT_UNKNOWN = 0
_DT_FIFO = 1
_DT_CHR = 2
_DT_DIR = 4
_DT_BLK = 6
_DT_REG = 8
_DT_LNK = 10
_DT_SOCK = 12

_MKDTEMP_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
_READ_CHUNK_MAX = 1024 * 1024


class _FsError(Exception):
    """System error captured on a worker thread, converted on the loop thread."""

    def __init__(
        self,
        error: OSError | None,
        syscall: str,
        path: str | None = None,
        dest: str | None = None,
        *,
        custom_code: str | None = None,
    ) -> None:
        super().__init__(syscall)
        self.error = error
        self.syscall = syscall
        self.path = path
        self.dest = dest
        self.custom_code = custom_code


def _to_js_error(runtime: Runtime, err: _FsError) -> js.Object:
    if err.custom_code == "ERR_FS_EISDIR":
        msg = f"Path is a directory: rm returned EISDIR (is a directory) {err.path}"
        obj = runtime.error_constructor.construct(msg)
        obj.set("errno", float(errno_mod.EISDIR))
        obj.set("code", "ERR_FS_EISDIR")
        obj.set("syscall", "rm")
        obj.set("path", err.path)
        return obj
    if err.custom_code == "MKDTEMP_EEXIST":
        return runtime.error_constructor.construct(
            f"EEXIST: file already exists, mkdtemp '{err.path}XXXXXX'"
        )
    assert err.error is not None
    return system_error(runtime, err.error, err.syscall, err.path, err.dest)


def _raise_js_error(runtime: Runtime, err: _FsError) -> Any:
    if err.custom_code is not None:
        raise js.ThrowError(_to_js_error(runtime, err))
    assert err.error is not None
    throw_system_error(runtime, err.error, err.syscall, err.path, err.dest)


def _threadpool_size(runtime: Runtime) -> int:
    raw = runtime.env.get("UV_THREADPOOL_SIZE")
    if raw is None or not raw.strip():
        return 4
    try:
        size = int(raw.strip())
    except ValueError:
        return 4
    if size <= 0:
        return 1
    return min(size, 1024)


class _WorkerPool:
    """Lazy daemon thread pool matching libuv's ``UV_THREADPOOL_SIZE``."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._queue: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._closed = False

    def submit(self, fn: Callable[[], None]) -> None:
        with self._lock:
            if self._closed:
                return
            if len(self._threads) < self._size:
                thread = threading.Thread(
                    target=self._worker, name="fs-worker", daemon=True
                )
                thread.start()
                self._threads.append(thread)
        self._queue.put(fn)

    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            item()
            # The job refers to its runtime, and the pool is only shut down
            # when that is freed: do not hold the job while waiting.
            del item

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            count = len(self._threads)
        for _ in range(count):
            self._queue.put(None)


def _resolve_path(runtime: Runtime, raw: Any) -> tuple[str | bytes, str]:
    """Return ``(os_path, display_path)`` resolved against ``runtime.cwd``."""
    if isinstance(raw, str):
        return os.path.join(runtime.cwd, raw), raw
    raw_bytes = bytes(runtime.realm.buffer_view(raw))
    display = os.fsdecode(raw_bytes)
    joined = os.path.join(os.fsencode(runtime.cwd), raw_bytes)
    return joined, display


def _display_only(runtime: Runtime, raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    return os.fsdecode(bytes(runtime.realm.buffer_view(raw)))


def _stat_tuple(realm: Any, st: os.stat_result, use_bigint: bool) -> js.Object:
    atime_ns = st.st_atime_ns
    mtime_ns = st.st_mtime_ns
    ctime_ns = st.st_ctime_ns
    birthtime_ns = getattr(st, "st_birthtime_ns", ctime_ns)
    if use_bigint:
        values: list[Any] = [
            js.BigInt(st.st_dev),
            js.BigInt(st.st_mode),
            js.BigInt(st.st_nlink),
            js.BigInt(st.st_uid),
            js.BigInt(st.st_gid),
            js.BigInt(st.st_rdev),
            js.BigInt(getattr(st, "st_blksize", 4096)),
            js.BigInt(st.st_ino),
            js.BigInt(st.st_size),
            js.BigInt(getattr(st, "st_blocks", 0)),
            js.BigInt(atime_ns // 1_000_000),
            js.BigInt(mtime_ns // 1_000_000),
            js.BigInt(ctime_ns // 1_000_000),
            js.BigInt(birthtime_ns // 1_000_000),
            js.BigInt(atime_ns),
            js.BigInt(mtime_ns),
            js.BigInt(ctime_ns),
            js.BigInt(birthtime_ns),
        ]
    else:
        values = [
            float(st.st_dev),
            float(st.st_mode),
            float(st.st_nlink),
            float(st.st_uid),
            float(st.st_gid),
            float(st.st_rdev),
            float(getattr(st, "st_blksize", 4096)),
            float(st.st_ino),
            float(st.st_size),
            float(getattr(st, "st_blocks", 0)),
            atime_ns / 1_000_000.0,
            mtime_ns / 1_000_000.0,
            ctime_ns / 1_000_000.0,
            birthtime_ns / 1_000_000.0,
        ]
    arr = realm.evaluate_script("[]")
    push = arr.get("push")
    for item in values:
        realm.call(push, arr, item)
    return arr


def _dirent_type_from_entry(entry: os.DirEntry[Any]) -> int:
    try:
        if entry.is_symlink():
            return _DT_LNK
        if entry.is_dir(follow_symlinks=False):
            return _DT_DIR
        if entry.is_file(follow_symlinks=False):
            return _DT_REG
        st = entry.stat(follow_symlinks=False)
        mode = st.st_mode
        if stat_mod.S_ISFIFO(mode):
            return _DT_FIFO
        if stat_mod.S_ISSOCK(mode):
            return _DT_SOCK
        if stat_mod.S_ISCHR(mode):
            return _DT_CHR
        if stat_mod.S_ISBLK(mode):
            return _DT_BLK
    except OSError:
        pass
    return _DT_UNKNOWN


def _build_readdir_result(
    realm: Any, rows: list[tuple[str | bytes, str | bytes, str, int]], as_buffer: bool
) -> js.Object:
    out = realm.evaluate_script("[]")
    push = out.get("push")
    for rel_val, name_val, parent_disp, dtype in rows:
        item = realm.evaluate_script("[]")
        item_push = item.get("push")
        if as_buffer:
            assert isinstance(rel_val, bytes)
            assert isinstance(name_val, bytes)
            realm.call(item_push, item, realm.create_array_buffer(rel_val))
            realm.call(item_push, item, realm.create_array_buffer(name_val))
        else:
            realm.call(item_push, item, rel_val)
            realm.call(item_push, item, name_val)
        realm.call(item_push, item, parent_disp)
        realm.call(item_push, item, float(dtype))
        realm.call(push, out, item)
    return out


def _build_constants(realm: Any) -> js.Object:
    const_obj = realm.evaluate_script("({})")
    names = [
        "F_OK",
        "R_OK",
        "W_OK",
        "X_OK",
        "O_RDONLY",
        "O_WRONLY",
        "O_RDWR",
        "O_CREAT",
        "O_EXCL",
        "O_NOCTTY",
        "O_TRUNC",
        "O_APPEND",
        "O_DIRECTORY",
        "O_NOFOLLOW",
        "O_SYNC",
        "O_DSYNC",
        "O_NONBLOCK",
        "O_CLOEXEC",
    ]
    for name in names:
        val = getattr(os, name, None)
        if val is not None:
            const_obj.set(name, float(val))

    stat_names = [
        "S_IFREG",
        "S_IFDIR",
        "S_IFCHR",
        "S_IFBLK",
        "S_IFIFO",
        "S_IFLNK",
        "S_IFSOCK",
        "S_IRWXU",
        "S_IRUSR",
        "S_IWUSR",
        "S_IXUSR",
        "S_IRWXG",
        "S_IRGRP",
        "S_IWGRP",
        "S_IXGRP",
        "S_IRWXO",
        "S_IROTH",
        "S_IWOTH",
        "S_IXOTH",
    ]
    const_obj.set("S_IFMT", float(0o170000))
    for name in stat_names:
        val = getattr(stat_mod, name, None)
        if isinstance(val, int):
            const_obj.set(name, float(val))

    const_obj.set("COPYFILE_EXCL", float(_COPYFILE_EXCL))
    const_obj.set("COPYFILE_FICLONE", float(_COPYFILE_FICLONE))
    const_obj.set("COPYFILE_FICLONE_FORCE", float(_COPYFILE_FICLONE_FORCE))
    const_obj.set("UV_FS_COPYFILE_EXCL", float(_COPYFILE_EXCL))
    const_obj.set("UV_FS_COPYFILE_FICLONE", float(_COPYFILE_FICLONE))
    const_obj.set("UV_FS_COPYFILE_FICLONE_FORCE", float(_COPYFILE_FICLONE_FORCE))

    const_obj.set("UV_DIRENT_UNKNOWN", float(_DT_UNKNOWN))
    const_obj.set("UV_DIRENT_FILE", float(_DT_REG))
    const_obj.set("UV_DIRENT_DIR", float(_DT_DIR))
    const_obj.set("UV_DIRENT_LINK", float(_DT_LNK))
    const_obj.set("UV_DIRENT_FIFO", float(_DT_FIFO))
    const_obj.set("UV_DIRENT_SOCKET", float(_DT_SOCK))
    const_obj.set("UV_DIRENT_CHAR", float(_DT_CHR))
    const_obj.set("UV_DIRENT_BLOCK", float(_DT_BLK))
    return const_obj


# Pure-Python system call workers (never touch runtime or realm) -------


def _read_all_fd(fd: int, close_after: bool) -> bytes:
    try:
        try:
            st = os.fstat(fd)
        except OSError as err:
            raise _FsError(err, "fstat") from None
        if stat_mod.S_ISDIR(st.st_mode):
            raise _FsError(
                IsADirectoryError(errno_mod.EISDIR, "illegal operation on a directory"),
                "read",
            )
        chunks: list[bytes] = []
        size = st.st_size
        read_size = min(max(65536, size), _READ_CHUNK_MAX) if size > 0 else 65536
        while True:
            try:
                chunk = os.read(fd, read_size)
            except OSError as err:
                raise _FsError(err, "read") from None
            if not chunk:
                break
            chunks.append(chunk)
            read_size = 65536 if size <= 0 else _READ_CHUNK_MAX
        return b"".join(chunks)
    finally:
        if close_after:
            try:
                os.close(fd)
            except OSError:
                pass


def _open_impl(os_path: str | bytes, display: str, flags: int, mode: int) -> int:
    try:
        return os.open(os_path, flags, mode)
    except OSError as err:
        raise _FsError(err, "open", display) from None


def _close_impl(fd: int) -> None:
    try:
        os.close(fd)
    except OSError as err:
        raise _FsError(err, "close") from None


def _fsync_impl(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as err:
        raise _FsError(err, "fsync") from None


def _read_impl(fd: int, length: int, position: int | None) -> bytes:
    try:
        if position is not None:
            return os.pread(fd, length, position)
        return os.read(fd, length)
    except OSError as err:
        raise _FsError(err, "read") from None


def _write_impl(fd: int, data: bytes, position: int | None) -> int:
    try:
        if position is not None:
            return os.pwrite(fd, data, position)
        return os.write(fd, data)
    except OSError as err:
        raise _FsError(err, "write") from None


def _read_file_impl(
    fd_or_path: int | str | bytes, display: str | None, flags: int
) -> bytes:
    if isinstance(fd_or_path, int):
        return _read_all_fd(fd_or_path, close_after=False)
    try:
        fd = os.open(fd_or_path, flags)
    except OSError as err:
        raise _FsError(err, "open", display) from None
    return _read_all_fd(fd, close_after=True)


def _write_file_impl(
    fd_or_path: int | str | bytes,
    display: str | None,
    data: bytes,
    flags: int,
    mode: int,
) -> None:
    if isinstance(fd_or_path, int):
        fd = fd_or_path
        close_after = False
    else:
        try:
            fd = os.open(fd_or_path, flags, mode)
        except OSError as err:
            raise _FsError(err, "open", display) from None
        close_after = True
    try:
        pos = 0
        while pos < len(data):
            try:
                n = os.write(fd, data[pos:])
            except OSError as err:
                raise _FsError(err, "write") from None
            if n <= 0:
                break
            pos += n
    finally:
        if close_after:
            try:
                os.close(fd)
            except OSError:
                pass


def _access_impl(os_path: str | bytes, display: str, mode: int) -> None:
    try:
        ok = os.access(os_path, mode)
    except OSError as err:
        raise _FsError(err, "access", display) from None
    if not ok:
        try:
            os.stat(os_path)
        except OSError as err:
            raise _FsError(err, "access", display) from None
        raise _FsError(
            PermissionError(errno_mod.EACCES, "permission denied"),
            "access",
            display,
        )


def _stat_impl(
    os_path: str | bytes,
    display: str,
    throw_if_no_entry: bool,
    *,
    follow_symlinks: bool,
) -> os.stat_result | None:
    syscall = "stat" if follow_symlinks else "lstat"
    try:
        return os.stat(os_path) if follow_symlinks else os.lstat(os_path)
    except OSError as err:
        if not throw_if_no_entry and err.errno in (
            errno_mod.ENOENT,
            errno_mod.ENOTDIR,
        ):
            return None
        raise _FsError(err, syscall, display) from None


def _fstat_impl(fd: int) -> os.stat_result:
    try:
        return os.fstat(fd)
    except OSError as err:
        raise _FsError(err, "fstat") from None


def _readdir_impl(
    os_path: str | bytes, display: str, recursive: bool, as_buffer: bool
) -> list[tuple[str | bytes, str | bytes, str, int]]:
    rows: list[tuple[str | bytes, str | bytes, str, int]] = []
    stack: list[tuple[str | bytes, str, str]] = [(os_path, "", display)]
    while stack:
        cur_os, rel_prefix, parent_disp = stack.pop()
        try:
            with os.scandir(cur_os) as it:
                entries = list(it)
        except OSError as err:
            err_path = display if rel_prefix == "" else parent_disp
            raise _FsError(err, "scandir", err_path) from None

        subdirs: list[tuple[str | bytes, str, str]] = []
        for entry in entries:
            name_raw = entry.name
            name_str = name_raw if isinstance(name_raw, str) else os.fsdecode(name_raw)
            dtype = _dirent_type_from_entry(entry)
            rel_name = name_str if not rel_prefix else f"{rel_prefix}{os.sep}{name_str}"
            if as_buffer:
                name_bytes = (
                    os.fsencode(name_raw) if isinstance(name_raw, str) else name_raw
                )
                rel_bytes = (
                    os.fsencode(rel_name)
                    if not isinstance(name_raw, bytes) or rel_prefix
                    else name_raw
                )
                rows.append((rel_bytes, name_bytes, parent_disp, dtype))
            else:
                rows.append((rel_name, name_str, parent_disp, dtype))

            if recursive and dtype == _DT_DIR:
                next_os = entry.path
                next_disp = (
                    f"{parent_disp}{os.sep}{name_str}"
                    if parent_disp and not parent_disp.endswith(os.sep)
                    else f"{parent_disp}{name_str}"
                )
                subdirs.append((next_os, rel_name, next_disp))

        stack.extend(reversed(subdirs))
    return rows


def _mkdir_impl(
    os_path: str | bytes, display: str, recursive: bool, mode: int
) -> str | None:
    if not recursive:
        try:
            os.mkdir(os_path, mode)
        except OSError as err:
            raise _FsError(err, "mkdir", display) from None
        return None

    if os.path.isdir(os_path):
        return None
    to_create: list[tuple[str | bytes, str]] = []
    cur_os = os_path
    cur_disp = display
    while True:
        if os.path.lexists(cur_os):
            if not os.path.isdir(cur_os):
                try:
                    os.mkdir(cur_os, mode)
                except OSError as err:
                    raise _FsError(err, "mkdir", cur_disp) from None
            break
        to_create.append((cur_os, cur_disp))
        parent_os = os.path.dirname(cur_os)
        parent_disp = os.path.dirname(cur_disp)
        if parent_os == cur_os:
            break
        cur_os = parent_os
        cur_disp = parent_disp

    first_created: str | None = None
    for p_os, p_disp in reversed(to_create):
        try:
            os.mkdir(p_os, mode)
        except FileExistsError:
            if not os.path.isdir(p_os):
                raise _FsError(
                    FileExistsError(errno_mod.EEXIST, "file already exists"),
                    "mkdir",
                    p_disp,
                ) from None
            continue
        except OSError as err:
            raise _FsError(err, "mkdir", p_disp) from None
        if first_created is None:
            first_created = p_disp
    return first_created


def _mkdtemp_impl(os_prefix: str | bytes, display: str) -> str:
    for _ in range(128):
        suffix = "".join(secrets.choice(_MKDTEMP_CHARS) for _ in range(6))
        candidate = (
            os_prefix + os.fsencode(suffix)
            if isinstance(os_prefix, bytes)
            else os_prefix + suffix
        )
        try:
            os.mkdir(candidate, 0o700)
            return display + suffix
        except FileExistsError:
            continue
        except OSError as err:
            raise _FsError(err, "mkdtemp", display + "XXXXXX") from None
    raise _FsError(None, "mkdtemp", display, custom_code="MKDTEMP_EEXIST")


def _rm_impl(os_path: str | bytes, display: str, recursive: bool, force: bool) -> None:
    try:
        st = os.lstat(os_path)
    except OSError as err:
        if force and err.errno == errno_mod.ENOENT:
            return
        raise _FsError(err, "lstat", display) from None

    if not stat_mod.S_ISDIR(st.st_mode):
        try:
            os.unlink(os_path)
        except OSError as err:
            if force and err.errno == errno_mod.ENOENT:
                return
            raise _FsError(err, "unlink", display) from None
        return

    if not recursive:
        raise _FsError(None, "rm", display, custom_code="ERR_FS_EISDIR")

    stack: list[tuple[str | bytes, str, bool]] = [(os_path, display, False)]
    while stack:
        cur_os, cur_disp, visited = stack.pop()
        if visited:
            try:
                os.rmdir(cur_os)
            except OSError as err:
                if not (force and err.errno == errno_mod.ENOENT):
                    raise _FsError(err, "rmdir", cur_disp) from None
            continue
        stack.append((cur_os, cur_disp, True))
        try:
            with os.scandir(cur_os) as it:
                entries = list(it)
        except OSError as err:
            if force and err.errno == errno_mod.ENOENT:
                continue
            raise _FsError(err, "scandir", cur_disp) from None
        for entry in entries:
            ename = (
                entry.name if isinstance(entry.name, str) else os.fsdecode(entry.name)
            )
            child_disp = (
                f"{cur_disp}{os.sep}{ename}"
                if cur_disp and not cur_disp.endswith(os.sep)
                else f"{cur_disp}{ename}"
            )
            try:
                is_dir = not entry.is_symlink() and entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir:
                stack.append((entry.path, child_disp, False))
            else:
                try:
                    os.unlink(entry.path)
                except OSError as err:
                    if not (force and err.errno == errno_mod.ENOENT):
                        raise _FsError(err, "unlink", child_disp) from None


def _rmdir_impl(os_path: str | bytes, display: str) -> None:
    try:
        os.rmdir(os_path)
    except OSError as err:
        raise _FsError(err, "rmdir", display) from None


def _unlink_impl(os_path: str | bytes, display: str) -> None:
    try:
        os.unlink(os_path)
    except OSError as err:
        raise _FsError(err, "unlink", display) from None


def _rename_impl(
    os_old: str | bytes, disp_old: str, os_new: str | bytes, disp_new: str
) -> None:
    try:
        os.rename(os_old, os_new)
    except OSError as err:
        raise _FsError(err, "rename", disp_old, disp_new) from None


def _copy_file_impl(
    os_src: str | bytes,
    disp_src: str,
    os_dest: str | bytes,
    disp_dest: str,
    flags_mode: int,
) -> None:
    if flags_mode & _COPYFILE_EXCL:
        try:
            src_fd = os.open(os_src, os.O_RDONLY)
        except OSError as err:
            raise _FsError(err, "copyfile", disp_src, disp_dest) from None
        try:
            try:
                st = os.fstat(src_fd)
                if stat_mod.S_ISDIR(st.st_mode):
                    raise _FsError(
                        IsADirectoryError(
                            errno_mod.EISDIR, "illegal operation on a directory"
                        ),
                        "copyfile",
                        disp_src,
                        disp_dest,
                    )
                dst_fd = os.open(
                    os_dest,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    st.st_mode & 0o777,
                )
            except OSError as err:
                raise _FsError(err, "copyfile", disp_src, disp_dest) from None
            try:
                while True:
                    chunk = os.read(src_fd, _READ_CHUNK_MAX)
                    if not chunk:
                        break
                    os.write(dst_fd, chunk)
            except OSError as err:
                raise _FsError(err, "copyfile", disp_src, disp_dest) from None
            finally:
                os.close(dst_fd)
        finally:
            os.close(src_fd)
        return

    try:
        shutil.copyfile(os_src, os_dest)
        shutil.copymode(os_src, os_dest)
    except OSError as err:
        raise _FsError(err, "copyfile", disp_src, disp_dest) from None


def _realpath_impl(os_path: str | bytes, display: str, native: bool) -> str:
    syscall = "realpath" if native else "lstat"
    err_path = (
        display
        if native
        else os.path.normpath(
            os_path if isinstance(os_path, str) else os.fsdecode(os_path)
        )
    )
    try:
        res = os.path.realpath(os_path, strict=True)
    except OSError as err:
        raise _FsError(err, syscall, err_path) from None
    return res if isinstance(res, str) else os.fsdecode(res)


def _readlink_impl(os_path: str | bytes, display: str) -> str:
    try:
        res = os.readlink(os_path)
    except OSError as err:
        raise _FsError(err, "readlink", display) from None
    return res if isinstance(res, str) else os.fsdecode(res)


def _symlink_impl(
    os_target: str | bytes, disp_target: str, os_path: str | bytes, disp_path: str
) -> None:
    try:
        os.symlink(os_target, os_path)
    except OSError as err:
        raise _FsError(err, "symlink", disp_target, disp_path) from None


def _link_impl(
    os_existing: str | bytes,
    disp_existing: str,
    os_new: str | bytes,
    disp_new: str,
) -> None:
    try:
        os.link(os_existing, os_new)
    except OSError as err:
        raise _FsError(err, "link", disp_existing, disp_new) from None


def _chmod_impl(os_path: str | bytes, display: str, mode: int) -> None:
    try:
        os.chmod(os_path, mode)
    except OSError as err:
        raise _FsError(err, "chmod", display) from None


def _utimes_impl(
    os_path: str | bytes, display: str, atime: float, mtime: float
) -> None:
    try:
        os.utime(os_path, (atime, mtime))
    except OSError as err:
        raise _FsError(err, "utime", display) from None


def _truncate_impl(os_path: str | bytes, display: str, length: int) -> None:
    try:
        fd = os.open(os_path, os.O_WRONLY)
    except OSError as err:
        raise _FsError(err, "open", display) from None
    try:
        os.ftruncate(fd, length)
    except OSError as err:
        raise _FsError(err, "ftruncate", display) from None
    finally:
        os.close(fd)


def _ftruncate_impl(fd: int, length: int) -> None:
    try:
        os.ftruncate(fd, length)
    except OSError as err:
        raise _FsError(err, "ftruncate") from None


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    loop = runtime.loop
    binding: Any = realm.evaluate_script("({})")
    binding.set("constants", _build_constants(realm))

    pool: _WorkerPool | None = None

    def _get_pool() -> _WorkerPool:
        nonlocal pool
        if pool is None:
            pool = _WorkerPool(_threadpool_size(runtime))
            weakref.finalize(runtime, pool.shutdown)
        return pool

    def _submit(
        work: Callable[[], Any],
        js_callback: Any,
        convert: Callable[[Any], Any],
    ) -> None:
        def on_complete(result: Any, error: BaseException | None) -> None:
            if error is not None:
                assert isinstance(error, _FsError)
                realm.call(js_callback, None, _to_js_error(runtime, error))
                return
            realm.call(js_callback, None, js.Null, convert(result))

        job = loop.start_job(on_complete)

        def worker_task() -> None:
            try:
                res = work()
            except _FsError as err:
                job.complete(None, err)
                return
            job.complete(res, None)

        _get_pool().submit(worker_task)

    def _run_sync(work: Callable[[], Any]) -> Any:
        try:
            return work()
        except _FsError as err:
            _raise_js_error(runtime, err)

    # Synchronous functions ----------------------------------------------

    def open_sync(raw_path: Any, flags: Any, mode: Any) -> float:
        os_path, display = _resolve_path(runtime, raw_path)
        return float(
            _run_sync(lambda: _open_impl(os_path, display, int(flags), int(mode)))
        )

    def close_sync(fd: Any) -> None:
        _run_sync(lambda: _close_impl(int(fd)))

    def fsync_sync(fd: Any) -> None:
        _run_sync(lambda: _fsync_impl(int(fd)))

    def read_sync(fd: Any, buf: Any, offset: Any, length: Any, position: Any) -> float:
        fd_i = int(fd)
        off = int(offset)
        n = int(length)
        pos = None if position is js.Null or position is js.Undefined else int(position)
        data = _run_sync(lambda: _read_impl(fd_i, n, pos))
        realm.buffer_view(buf)[off : off + len(data)] = data
        return float(len(data))

    def write_sync(fd: Any, buf: Any, offset: Any, length: Any, position: Any) -> float:
        fd_i = int(fd)
        off = int(offset)
        n = int(length)
        pos = None if position is js.Null or position is js.Undefined else int(position)
        data = bytes(realm.buffer_view(buf)[off : off + n])
        return float(_run_sync(lambda: _write_impl(fd_i, data, pos)))

    def read_file_sync(path_or_fd: Any, flags: Any) -> js.Object:
        if isinstance(path_or_fd, float):
            target: int | str | bytes = int(path_or_fd)
            display: str | None = None
        else:
            target, display = _resolve_path(runtime, path_or_fd)
        data = _run_sync(lambda: _read_file_impl(target, display, int(flags)))
        return realm.create_array_buffer(data)

    def write_file_sync(
        path_or_fd: Any, buf: Any, offset: Any, length: Any, flags: Any, mode: Any
    ) -> None:
        data = bytes(realm.buffer_view(buf)[int(offset) : int(offset) + int(length)])
        if isinstance(path_or_fd, float):
            target: int | str | bytes = int(path_or_fd)
            display: str | None = None
        else:
            target, display = _resolve_path(runtime, path_or_fd)
        _run_sync(
            lambda: _write_file_impl(target, display, data, int(flags), int(mode))
        )

    def exists_sync(raw_path: Any) -> bool:
        os_path, _ = _resolve_path(runtime, raw_path)
        try:
            os.stat(os_path)
            return True
        except OSError:
            return False

    def access_sync(raw_path: Any, mode: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _access_impl(os_path, display, int(mode)))

    def stat_sync(raw_path: Any, use_bigint: Any, throw_if_no_entry: Any) -> Any:
        os_path, display = _resolve_path(runtime, raw_path)
        st = _run_sync(
            lambda: _stat_impl(
                os_path, display, bool(throw_if_no_entry), follow_symlinks=True
            )
        )
        return js.Undefined if st is None else _stat_tuple(realm, st, bool(use_bigint))

    def lstat_sync(raw_path: Any, use_bigint: Any, throw_if_no_entry: Any) -> Any:
        os_path, display = _resolve_path(runtime, raw_path)
        st = _run_sync(
            lambda: _stat_impl(
                os_path, display, bool(throw_if_no_entry), follow_symlinks=False
            )
        )
        return js.Undefined if st is None else _stat_tuple(realm, st, bool(use_bigint))

    def fstat_sync(fd: Any, use_bigint: Any) -> Any:
        st = _run_sync(lambda: _fstat_impl(int(fd)))
        return _stat_tuple(realm, st, bool(use_bigint))

    def readdir_sync(raw_path: Any, recursive: Any, as_buffer: Any) -> js.Object:
        os_path, display = _resolve_path(runtime, raw_path)
        as_buf = bool(as_buffer)
        rows = _run_sync(
            lambda: _readdir_impl(os_path, display, bool(recursive), as_buf)
        )
        return _build_readdir_result(realm, rows, as_buf)

    def mkdir_sync(raw_path: Any, recursive: Any, mode: Any) -> Any:
        os_path, display = _resolve_path(runtime, raw_path)
        created = _run_sync(
            lambda: _mkdir_impl(os_path, display, bool(recursive), int(mode))
        )
        return created if created is not None else js.Undefined

    def mkdtemp_sync(raw_prefix: Any) -> str:
        os_prefix, display = _resolve_path(runtime, raw_prefix)
        return _run_sync(lambda: _mkdtemp_impl(os_prefix, display))

    def rm_sync(raw_path: Any, recursive: Any, force: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _rm_impl(os_path, display, bool(recursive), bool(force)))

    def rmdir_sync(raw_path: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _rmdir_impl(os_path, display))

    def unlink_sync(raw_path: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _unlink_impl(os_path, display))

    def rename_sync(raw_old: Any, raw_new: Any) -> None:
        os_old, disp_old = _resolve_path(runtime, raw_old)
        os_new, disp_new = _resolve_path(runtime, raw_new)
        _run_sync(lambda: _rename_impl(os_old, disp_old, os_new, disp_new))

    def copy_file_sync(raw_src: Any, raw_dest: Any, mode: Any) -> None:
        os_src, disp_src = _resolve_path(runtime, raw_src)
        os_dest, disp_dest = _resolve_path(runtime, raw_dest)
        _run_sync(
            lambda: _copy_file_impl(os_src, disp_src, os_dest, disp_dest, int(mode))
        )

    def realpath_sync(raw_path: Any, native: Any) -> str:
        os_path, display = _resolve_path(runtime, raw_path)
        return _run_sync(lambda: _realpath_impl(os_path, display, bool(native)))

    def readlink_sync(raw_path: Any) -> str:
        os_path, display = _resolve_path(runtime, raw_path)
        return _run_sync(lambda: _readlink_impl(os_path, display))

    def symlink_sync(raw_target: Any, raw_path: Any) -> None:
        disp_target = _display_only(runtime, raw_target)
        os_target = (
            raw_target
            if isinstance(raw_target, str)
            else bytes(runtime.realm.buffer_view(raw_target))
        )
        os_path, disp_path = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _symlink_impl(os_target, disp_target, os_path, disp_path))

    def link_sync(raw_existing: Any, raw_new: Any) -> None:
        os_existing, disp_existing = _resolve_path(runtime, raw_existing)
        os_new, disp_new = _resolve_path(runtime, raw_new)
        _run_sync(lambda: _link_impl(os_existing, disp_existing, os_new, disp_new))

    def chmod_sync(raw_path: Any, mode: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _chmod_impl(os_path, display, int(mode)))

    def utimes_sync(raw_path: Any, atime: Any, mtime: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _utimes_impl(os_path, display, float(atime), float(mtime)))

    def truncate_sync(raw_path: Any, length: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _run_sync(lambda: _truncate_impl(os_path, display, int(length)))

    def ftruncate_sync(fd: Any, length: Any) -> None:
        _run_sync(lambda: _ftruncate_impl(int(fd), int(length)))

    # Asynchronous functions (run syscall on worker, callback in poll) -----

    def open_async(raw_path: Any, flags: Any, mode: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        flags_i, mode_i = int(flags), int(mode)
        _submit(lambda: _open_impl(os_path, display, flags_i, mode_i), cb, float)

    def close_async(fd: Any, cb: Any) -> None:
        fd_i = int(fd)
        _submit(lambda: _close_impl(fd_i), cb, lambda _r: js.Undefined)

    def fsync_async(fd: Any, cb: Any) -> None:
        fd_i = int(fd)
        _submit(lambda: _fsync_impl(fd_i), cb, lambda _r: js.Undefined)

    def read_async(
        fd: Any, _buf: Any, _offset: Any, length: Any, position: Any, cb: Any
    ) -> None:
        fd_i = int(fd)
        n = int(length)
        pos = None if position is js.Null or position is js.Undefined else int(position)
        _submit(
            lambda: _read_impl(fd_i, n, pos),
            cb,
            lambda data: realm.create_array_buffer(data),
        )

    def write_async(
        fd: Any, buf: Any, offset: Any, length: Any, position: Any, cb: Any
    ) -> None:
        fd_i = int(fd)
        off = int(offset)
        n = int(length)
        pos = None if position is js.Null or position is js.Undefined else int(position)
        data = bytes(realm.buffer_view(buf)[off : off + n])
        _submit(lambda: _write_impl(fd_i, data, pos), cb, float)

    def read_file_async(path_or_fd: Any, flags: Any, cb: Any) -> None:
        if isinstance(path_or_fd, float):
            target: int | str | bytes = int(path_or_fd)
            display: str | None = None
        else:
            target, display = _resolve_path(runtime, path_or_fd)
        flags_i = int(flags)
        _submit(
            lambda: _read_file_impl(target, display, flags_i),
            cb,
            lambda data: realm.create_array_buffer(data),
        )

    def write_file_async(
        path_or_fd: Any,
        buf: Any,
        offset: Any,
        length: Any,
        flags: Any,
        mode: Any,
        cb: Any,
    ) -> None:
        data = bytes(realm.buffer_view(buf)[int(offset) : int(offset) + int(length)])
        if isinstance(path_or_fd, float):
            target: int | str | bytes = int(path_or_fd)
            display: str | None = None
        else:
            target, display = _resolve_path(runtime, path_or_fd)
        flags_i, mode_i = int(flags), int(mode)
        _submit(
            lambda: _write_file_impl(target, display, data, flags_i, mode_i),
            cb,
            lambda _r: js.Undefined,
        )

    def access_async(raw_path: Any, mode: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        mode_i = int(mode)
        _submit(
            lambda: _access_impl(os_path, display, mode_i), cb, lambda _r: js.Undefined
        )

    def stat_async(
        raw_path: Any, use_bigint: Any, throw_if_no_entry: Any, cb: Any
    ) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        bigint_b = bool(use_bigint)
        throw_b = bool(throw_if_no_entry)
        _submit(
            lambda: _stat_impl(os_path, display, throw_b, follow_symlinks=True),
            cb,
            lambda st: js.Undefined if st is None else _stat_tuple(realm, st, bigint_b),
        )

    def lstat_async(
        raw_path: Any, use_bigint: Any, throw_if_no_entry: Any, cb: Any
    ) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        bigint_b = bool(use_bigint)
        throw_b = bool(throw_if_no_entry)
        _submit(
            lambda: _stat_impl(os_path, display, throw_b, follow_symlinks=False),
            cb,
            lambda st: js.Undefined if st is None else _stat_tuple(realm, st, bigint_b),
        )

    def fstat_async(fd: Any, use_bigint: Any, cb: Any) -> None:
        fd_i = int(fd)
        bigint_b = bool(use_bigint)
        _submit(
            lambda: _fstat_impl(fd_i),
            cb,
            lambda st: _stat_tuple(realm, st, bigint_b),
        )

    def readdir_async(raw_path: Any, recursive: Any, as_buffer: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        rec_b = bool(recursive)
        as_buf = bool(as_buffer)
        _submit(
            lambda: _readdir_impl(os_path, display, rec_b, as_buf),
            cb,
            lambda rows: _build_readdir_result(realm, rows, as_buf),
        )

    def mkdir_async(raw_path: Any, recursive: Any, mode: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        rec_b = bool(recursive)
        mode_i = int(mode)
        _submit(
            lambda: _mkdir_impl(os_path, display, rec_b, mode_i),
            cb,
            lambda created: created if created is not None else js.Undefined,
        )

    def mkdtemp_async(raw_prefix: Any, cb: Any) -> None:
        os_prefix, display = _resolve_path(runtime, raw_prefix)
        _submit(lambda: _mkdtemp_impl(os_prefix, display), cb, lambda res: res)

    def rm_async(raw_path: Any, recursive: Any, force: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        rec_b, force_b = bool(recursive), bool(force)
        _submit(
            lambda: _rm_impl(os_path, display, rec_b, force_b),
            cb,
            lambda _r: js.Undefined,
        )

    def rmdir_async(raw_path: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _submit(lambda: _rmdir_impl(os_path, display), cb, lambda _r: js.Undefined)

    def unlink_async(raw_path: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _submit(lambda: _unlink_impl(os_path, display), cb, lambda _r: js.Undefined)

    def rename_async(raw_old: Any, raw_new: Any, cb: Any) -> None:
        os_old, disp_old = _resolve_path(runtime, raw_old)
        os_new, disp_new = _resolve_path(runtime, raw_new)
        _submit(
            lambda: _rename_impl(os_old, disp_old, os_new, disp_new),
            cb,
            lambda _r: js.Undefined,
        )

    def copy_file_async(raw_src: Any, raw_dest: Any, mode: Any, cb: Any) -> None:
        os_src, disp_src = _resolve_path(runtime, raw_src)
        os_dest, disp_dest = _resolve_path(runtime, raw_dest)
        mode_i = int(mode)
        _submit(
            lambda: _copy_file_impl(os_src, disp_src, os_dest, disp_dest, mode_i),
            cb,
            lambda _r: js.Undefined,
        )

    def realpath_async(raw_path: Any, native: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        native_b = bool(native)
        _submit(lambda: _realpath_impl(os_path, display, native_b), cb, lambda res: res)

    def readlink_async(raw_path: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        _submit(lambda: _readlink_impl(os_path, display), cb, lambda res: res)

    def symlink_async(raw_target: Any, raw_path: Any, cb: Any) -> None:
        disp_target = _display_only(runtime, raw_target)
        os_target = (
            raw_target
            if isinstance(raw_target, str)
            else bytes(runtime.realm.buffer_view(raw_target))
        )
        os_path, disp_path = _resolve_path(runtime, raw_path)
        _submit(
            lambda: _symlink_impl(os_target, disp_target, os_path, disp_path),
            cb,
            lambda _r: js.Undefined,
        )

    def link_async(raw_existing: Any, raw_new: Any, cb: Any) -> None:
        os_existing, disp_existing = _resolve_path(runtime, raw_existing)
        os_new, disp_new = _resolve_path(runtime, raw_new)
        _submit(
            lambda: _link_impl(os_existing, disp_existing, os_new, disp_new),
            cb,
            lambda _r: js.Undefined,
        )

    def chmod_async(raw_path: Any, mode: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        mode_i = int(mode)
        _submit(
            lambda: _chmod_impl(os_path, display, mode_i), cb, lambda _r: js.Undefined
        )

    def utimes_async(raw_path: Any, atime: Any, mtime: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        at, mt = float(atime), float(mtime)
        _submit(
            lambda: _utimes_impl(os_path, display, at, mt),
            cb,
            lambda _r: js.Undefined,
        )

    def truncate_async(raw_path: Any, length: Any, cb: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        length_i = int(length)
        _submit(
            lambda: _truncate_impl(os_path, display, length_i),
            cb,
            lambda _r: js.Undefined,
        )

    def ftruncate_async(fd: Any, length: Any, cb: Any) -> None:
        fd_i, length_i = int(fd), int(length)
        _submit(lambda: _ftruncate_impl(fd_i, length_i), cb, lambda _r: js.Undefined)

    for name, fn, arity in (
        ("openSync", open_sync, 3),
        ("closeSync", close_sync, 1),
        ("fsyncSync", fsync_sync, 1),
        ("readSync", read_sync, 5),
        ("writeSync", write_sync, 5),
        ("readFileSync", read_file_sync, 2),
        ("writeFileSync", write_file_sync, 6),
        ("existsSync", exists_sync, 1),
        ("accessSync", access_sync, 2),
        ("statSync", stat_sync, 3),
        ("lstatSync", lstat_sync, 3),
        ("fstatSync", fstat_sync, 2),
        ("readdirSync", readdir_sync, 3),
        ("mkdirSync", mkdir_sync, 3),
        ("mkdtempSync", mkdtemp_sync, 1),
        ("rmSync", rm_sync, 3),
        ("rmdirSync", rmdir_sync, 1),
        ("unlinkSync", unlink_sync, 1),
        ("renameSync", rename_sync, 2),
        ("copyFileSync", copy_file_sync, 3),
        ("realpathSync", realpath_sync, 2),
        ("readlinkSync", readlink_sync, 1),
        ("symlinkSync", symlink_sync, 2),
        ("linkSync", link_sync, 2),
        ("chmodSync", chmod_sync, 2),
        ("utimesSync", utimes_sync, 3),
        ("truncateSync", truncate_sync, 2),
        ("ftruncateSync", ftruncate_sync, 2),
        ("openAsync", open_async, 4),
        ("closeAsync", close_async, 2),
        ("fsyncAsync", fsync_async, 2),
        ("readAsync", read_async, 6),
        ("writeAsync", write_async, 6),
        ("readFileAsync", read_file_async, 3),
        ("writeFileAsync", write_file_async, 7),
        ("accessAsync", access_async, 3),
        ("statAsync", stat_async, 4),
        ("lstatAsync", lstat_async, 4),
        ("fstatAsync", fstat_async, 3),
        ("readdirAsync", readdir_async, 4),
        ("mkdirAsync", mkdir_async, 4),
        ("mkdtempAsync", mkdtemp_async, 2),
        ("rmAsync", rm_async, 4),
        ("rmdirAsync", rmdir_async, 2),
        ("unlinkAsync", unlink_async, 2),
        ("renameAsync", rename_async, 3),
        ("copyFileAsync", copy_file_async, 4),
        ("realpathAsync", realpath_async, 3),
        ("readlinkAsync", readlink_async, 2),
        ("symlinkAsync", symlink_async, 3),
        ("linkAsync", link_async, 3),
        ("chmodAsync", chmod_async, 3),
        ("utimesAsync", utimes_async, 4),
        ("truncateAsync", truncate_async, 3),
        ("ftruncateAsync", ftruncate_async, 3),
    ):
        binding.set(name, realm.host_function(fn, name, arity))
    return binding
