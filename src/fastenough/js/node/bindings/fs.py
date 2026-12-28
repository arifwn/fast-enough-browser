"""``internalBinding('fs')``: synchronous POSIX/Win32 filesystem operations."""

from __future__ import annotations

import errno as errno_mod
import os
import secrets
import shutil
import stat as stat_mod
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.js.node.errors import throw_system_error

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


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    binding.set("constants", _build_constants(realm))

    def _read_all_fd(fd: int, close_after: bool) -> bytes:
        try:
            try:
                st = os.fstat(fd)
            except OSError as err:
                throw_system_error(runtime, err, "fstat")
            if stat_mod.S_ISDIR(st.st_mode):
                throw_system_error(
                    runtime,
                    IsADirectoryError(
                        errno_mod.EISDIR, "illegal operation on a directory"
                    ),
                    "read",
                )
            chunks: list[bytes] = []
            size = st.st_size
            read_size = max(65536, size) if size > 0 else 65536
            while True:
                try:
                    chunk = os.read(fd, read_size)
                except OSError as err:
                    throw_system_error(runtime, err, "read")
                if not chunk:
                    break
                chunks.append(chunk)
                read_size = 65536
            return b"".join(chunks)
        finally:
            if close_after:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def open_sync(raw_path: Any, flags: Any, mode: Any) -> float:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            fd = os.open(os_path, int(flags), int(mode))
        except OSError as err:
            throw_system_error(runtime, err, "open", display)
        return float(fd)

    def close_sync(fd: Any) -> None:
        try:
            os.close(int(fd))
        except OSError as err:
            throw_system_error(runtime, err, "close")

    def fsync_sync(fd: Any) -> None:
        try:
            os.fsync(int(fd))
        except OSError as err:
            throw_system_error(runtime, err, "fsync")

    def read_sync(fd: Any, buf: Any, offset: Any, length: Any, position: Any) -> float:
        fd_i = int(fd)
        off = int(offset)
        n = int(length)
        view = realm.buffer_view(buf)
        try:
            if position is not js.Null and position is not js.Undefined:
                data = os.pread(fd_i, n, int(position))
            else:
                data = os.read(fd_i, n)
        except OSError as err:
            throw_system_error(runtime, err, "read")
        view[off : off + len(data)] = data
        return float(len(data))

    def write_sync(fd: Any, buf: Any, offset: Any, length: Any, position: Any) -> float:
        fd_i = int(fd)
        off = int(offset)
        n = int(length)
        data = bytes(realm.buffer_view(buf)[off : off + n])
        try:
            if position is not js.Null and position is not js.Undefined:
                written = os.pwrite(fd_i, data, int(position))
            else:
                written = os.write(fd_i, data)
        except OSError as err:
            throw_system_error(runtime, err, "write")
        return float(written)

    def read_file_sync(path_or_fd: Any, flags: Any) -> js.Object:
        if isinstance(path_or_fd, float):
            data = _read_all_fd(int(path_or_fd), close_after=False)
            return realm.create_array_buffer(data)
        os_path, display = _resolve_path(runtime, path_or_fd)
        try:
            fd = os.open(os_path, int(flags))
        except OSError as err:
            throw_system_error(runtime, err, "open", display)
        data = _read_all_fd(fd, close_after=True)
        return realm.create_array_buffer(data)

    def write_file_sync(
        path_or_fd: Any, buf: Any, offset: Any, length: Any, flags: Any, mode: Any
    ) -> None:
        data = bytes(realm.buffer_view(buf)[int(offset) : int(offset) + int(length)])
        if isinstance(path_or_fd, float):
            fd = int(path_or_fd)
            close_after = False
        else:
            os_path, display = _resolve_path(runtime, path_or_fd)
            try:
                fd = os.open(os_path, int(flags), int(mode))
            except OSError as err:
                throw_system_error(runtime, err, "open", display)
            close_after = True
        try:
            pos = 0
            while pos < len(data):
                try:
                    n = os.write(fd, data[pos:])
                except OSError as err:
                    throw_system_error(runtime, err, "write")
                if n <= 0:
                    break
                pos += n
        finally:
            if close_after:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def exists_sync(raw_path: Any) -> bool:
        os_path, _ = _resolve_path(runtime, raw_path)
        try:
            os.stat(os_path)
            return True
        except OSError:
            return False

    def access_sync(raw_path: Any, mode: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            ok = os.access(os_path, int(mode))
        except OSError as err:
            throw_system_error(runtime, err, "access", display)
        if not ok:
            # os.access returns False without raising when permission is denied or missing.
            try:
                os.stat(os_path)
            except OSError as err:
                throw_system_error(runtime, err, "access", display)
            throw_system_error(
                runtime,
                PermissionError(errno_mod.EACCES, "permission denied"),
                "access",
                display,
            )

    def stat_sync(raw_path: Any, use_bigint: Any, throw_if_no_entry: Any) -> Any:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            st = os.stat(os_path)
        except OSError as err:
            if not throw_if_no_entry and err.errno in (
                errno_mod.ENOENT,
                errno_mod.ENOTDIR,
            ):
                return js.Undefined
            throw_system_error(runtime, err, "stat", display)
        return _stat_tuple(realm, st, bool(use_bigint))

    def lstat_sync(raw_path: Any, use_bigint: Any, throw_if_no_entry: Any) -> Any:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            st = os.lstat(os_path)
        except OSError as err:
            if not throw_if_no_entry and err.errno in (
                errno_mod.ENOENT,
                errno_mod.ENOTDIR,
            ):
                return js.Undefined
            throw_system_error(runtime, err, "lstat", display)
        return _stat_tuple(realm, st, bool(use_bigint))

    def fstat_sync(fd: Any, use_bigint: Any) -> Any:
        try:
            st = os.fstat(int(fd))
        except OSError as err:
            throw_system_error(runtime, err, "fstat")
        return _stat_tuple(realm, st, bool(use_bigint))

    def readdir_sync(raw_path: Any, recursive: Any, as_buffer: Any) -> js.Object:
        os_path, display = _resolve_path(runtime, raw_path)

        out = realm.evaluate_script("[]")
        push = out.get("push")

        stack: list[tuple[str | bytes, str, str]] = [(os_path, "", display)]
        while stack:
            cur_os, rel_prefix, parent_disp = stack.pop()
            try:
                with os.scandir(cur_os) as it:
                    entries = list(it)
            except OSError as err:
                err_path = display if rel_prefix == "" else parent_disp
                throw_system_error(runtime, err, "scandir", err_path)

            subdirs: list[tuple[str | bytes, str, str]] = []
            for entry in entries:
                name_raw = entry.name
                name_str = (
                    name_raw if isinstance(name_raw, str) else os.fsdecode(name_raw)
                )
                dtype = _dirent_type_from_entry(entry)
                rel_name = (
                    name_str if not rel_prefix else f"{rel_prefix}{os.sep}{name_str}"
                )
                item = realm.evaluate_script("[]")
                item_push = item.get("push")
                if as_buffer:
                    name_bytes = (
                        os.fsencode(name_raw) if isinstance(name_raw, str) else name_raw
                    )
                    rel_bytes = (
                        os.fsencode(rel_name)
                        if not isinstance(name_raw, bytes) or rel_prefix
                        else name_raw
                    )
                    realm.call(item_push, item, realm.create_array_buffer(rel_bytes))
                    realm.call(item_push, item, realm.create_array_buffer(name_bytes))
                else:
                    realm.call(item_push, item, rel_name)
                    realm.call(item_push, item, name_str)
                realm.call(item_push, item, parent_disp)
                realm.call(item_push, item, float(dtype))
                realm.call(push, out, item)

                if recursive and dtype == _DT_DIR:
                    next_os = entry.path
                    next_disp = (
                        f"{parent_disp}{os.sep}{name_str}"
                        if parent_disp and not parent_disp.endswith(os.sep)
                        else f"{parent_disp}{name_str}"
                    )
                    subdirs.append((next_os, rel_name, next_disp))

            # Push in reverse so pop() visits directories in scandir order.
            stack.extend(reversed(subdirs))
        return out

    def mkdir_sync(raw_path: Any, recursive: Any, mode: Any) -> Any:
        os_path, display = _resolve_path(runtime, raw_path)
        m = int(mode)
        if not recursive:
            try:
                os.mkdir(os_path, m)
            except OSError as err:
                throw_system_error(runtime, err, "mkdir", display)
            return js.Undefined

        # Walk missing parents up from target to find the first created path.
        if os.path.isdir(os_path):
            return js.Undefined
        to_create: list[tuple[str | bytes, str]] = []
        cur_os = os_path
        cur_disp = display
        while True:
            if os.path.lexists(cur_os):
                if not os.path.isdir(cur_os):
                    try:
                        os.mkdir(cur_os, m)
                    except OSError as err:
                        throw_system_error(runtime, err, "mkdir", cur_disp)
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
                os.mkdir(p_os, m)
            except FileExistsError:
                if not os.path.isdir(p_os):
                    throw_system_error(
                        runtime,
                        FileExistsError(errno_mod.EEXIST, "file already exists"),
                        "mkdir",
                        p_disp,
                    )
                continue
            except OSError as err:
                throw_system_error(runtime, err, "mkdir", p_disp)
            if first_created is None:
                first_created = p_disp
        return first_created if first_created is not None else js.Undefined

    def mkdtemp_sync(raw_prefix: Any) -> str:
        os_prefix, display = _resolve_path(runtime, raw_prefix)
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
                throw_system_error(runtime, err, "mkdtemp", display + "XXXXXX")
        raise js.ThrowError(
            runtime.realm.global_object.get("Error").construct(
                f"EEXIST: file already exists, mkdtemp '{display}XXXXXX'"
            )
        )

    def rm_sync(raw_path: Any, recursive: Any, force: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            st = os.lstat(os_path)
        except OSError as err:
            if force and err.errno == errno_mod.ENOENT:
                return
            throw_system_error(runtime, err, "lstat", display)

        if not stat_mod.S_ISDIR(st.st_mode):
            try:
                os.unlink(os_path)
            except OSError as err:
                if force and err.errno == errno_mod.ENOENT:
                    return
                throw_system_error(runtime, err, "unlink", display)
            return

        if not recursive:
            msg = f"Path is a directory: rm returned EISDIR (is a directory) {display}"
            err_obj = realm.global_object.get("Error").construct(msg)
            err_obj.set("errno", float(errno_mod.EISDIR))
            err_obj.set("code", "ERR_FS_EISDIR")
            err_obj.set("syscall", "rm")
            err_obj.set("path", display)
            raise js.ThrowError(err_obj)

        # Iterative post-order directory removal.
        stack: list[tuple[str | bytes, str, bool]] = [(os_path, display, False)]
        while stack:
            cur_os, cur_disp, visited = stack.pop()
            if visited:
                try:
                    os.rmdir(cur_os)
                except OSError as err:
                    if not (force and err.errno == errno_mod.ENOENT):
                        throw_system_error(runtime, err, "rmdir", cur_disp)
                continue
            stack.append((cur_os, cur_disp, True))
            try:
                with os.scandir(cur_os) as it:
                    entries = list(it)
            except OSError as err:
                if force and err.errno == errno_mod.ENOENT:
                    continue
                throw_system_error(runtime, err, "scandir", cur_disp)
            for entry in entries:
                ename = (
                    entry.name
                    if isinstance(entry.name, str)
                    else os.fsdecode(entry.name)
                )
                child_disp = (
                    f"{cur_disp}{os.sep}{ename}"
                    if cur_disp and not cur_disp.endswith(os.sep)
                    else f"{cur_disp}{ename}"
                )
                try:
                    is_dir = not entry.is_symlink() and entry.is_dir(
                        follow_symlinks=False
                    )
                except OSError:
                    is_dir = False
                if is_dir:
                    stack.append((entry.path, child_disp, False))
                else:
                    try:
                        os.unlink(entry.path)
                    except OSError as err:
                        if not (force and err.errno == errno_mod.ENOENT):
                            throw_system_error(runtime, err, "unlink", child_disp)

    def rmdir_sync(raw_path: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            os.rmdir(os_path)
        except OSError as err:
            throw_system_error(runtime, err, "rmdir", display)

    def unlink_sync(raw_path: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            os.unlink(os_path)
        except OSError as err:
            throw_system_error(runtime, err, "unlink", display)

    def rename_sync(raw_old: Any, raw_new: Any) -> None:
        os_old, disp_old = _resolve_path(runtime, raw_old)
        os_new, disp_new = _resolve_path(runtime, raw_new)
        try:
            os.rename(os_old, os_new)
        except OSError as err:
            throw_system_error(runtime, err, "rename", disp_old, disp_new)

    def copy_file_sync(raw_src: Any, raw_dest: Any, mode: Any) -> None:
        os_src, disp_src = _resolve_path(runtime, raw_src)
        os_dest, disp_dest = _resolve_path(runtime, raw_dest)
        flags_mode = int(mode)
        if flags_mode & _COPYFILE_EXCL:
            try:
                src_fd = os.open(os_src, os.O_RDONLY)
            except OSError as err:
                throw_system_error(runtime, err, "copyfile", disp_src, disp_dest)
            try:
                try:
                    st = os.fstat(src_fd)
                    if stat_mod.S_ISDIR(st.st_mode):
                        throw_system_error(
                            runtime,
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
                    throw_system_error(runtime, err, "copyfile", disp_src, disp_dest)
                try:
                    while True:
                        chunk = os.read(src_fd, 1024 * 1024)
                        if not chunk:
                            break
                        os.write(dst_fd, chunk)
                except OSError as err:
                    throw_system_error(runtime, err, "copyfile", disp_src, disp_dest)
                finally:
                    os.close(dst_fd)
            finally:
                os.close(src_fd)
            return

        try:
            shutil.copyfile(os_src, os_dest)
            shutil.copymode(os_src, os_dest)
        except OSError as err:
            throw_system_error(runtime, err, "copyfile", disp_src, disp_dest)

    def realpath_sync(raw_path: Any, native: Any) -> str:
        os_path, display = _resolve_path(runtime, raw_path)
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
            throw_system_error(runtime, err, syscall, err_path)
        return res if isinstance(res, str) else os.fsdecode(res)

    def readlink_sync(raw_path: Any) -> str:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            res = os.readlink(os_path)
        except OSError as err:
            throw_system_error(runtime, err, "readlink", display)
        return res if isinstance(res, str) else os.fsdecode(res)

    def symlink_sync(raw_target: Any, raw_path: Any) -> None:
        disp_target = _display_only(runtime, raw_target)
        os_target = (
            raw_target
            if isinstance(raw_target, str)
            else bytes(runtime.realm.buffer_view(raw_target))
        )
        os_path, disp_path = _resolve_path(runtime, raw_path)
        try:
            os.symlink(os_target, os_path)
        except OSError as err:
            throw_system_error(runtime, err, "symlink", disp_target, disp_path)

    def link_sync(raw_existing: Any, raw_new: Any) -> None:
        os_existing, disp_existing = _resolve_path(runtime, raw_existing)
        os_new, disp_new = _resolve_path(runtime, raw_new)
        try:
            os.link(os_existing, os_new)
        except OSError as err:
            throw_system_error(runtime, err, "link", disp_existing, disp_new)

    def chmod_sync(raw_path: Any, mode: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            os.chmod(os_path, int(mode))
        except OSError as err:
            throw_system_error(runtime, err, "chmod", display)

    def utimes_sync(raw_path: Any, atime: Any, mtime: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            os.utime(os_path, (float(atime), float(mtime)))
        except OSError as err:
            throw_system_error(runtime, err, "utime", display)

    def truncate_sync(raw_path: Any, length: Any) -> None:
        os_path, display = _resolve_path(runtime, raw_path)
        try:
            fd = os.open(os_path, os.O_WRONLY)
        except OSError as err:
            throw_system_error(runtime, err, "open", display)
        try:
            os.ftruncate(fd, int(length))
        except OSError as err:
            throw_system_error(runtime, err, "ftruncate", display)
        finally:
            os.close(fd)

    def ftruncate_sync(fd: Any, length: Any) -> None:
        try:
            os.ftruncate(int(fd), int(length))
        except OSError as err:
            throw_system_error(runtime, err, "ftruncate")

    binding.set("openSync", realm.host_function(open_sync, "openSync", 3))
    binding.set("closeSync", realm.host_function(close_sync, "closeSync", 1))
    binding.set("fsyncSync", realm.host_function(fsync_sync, "fsyncSync", 1))
    binding.set("readSync", realm.host_function(read_sync, "readSync", 5))
    binding.set("writeSync", realm.host_function(write_sync, "writeSync", 5))
    binding.set("readFileSync", realm.host_function(read_file_sync, "readFileSync", 2))
    binding.set(
        "writeFileSync", realm.host_function(write_file_sync, "writeFileSync", 6)
    )
    binding.set("existsSync", realm.host_function(exists_sync, "existsSync", 1))
    binding.set("accessSync", realm.host_function(access_sync, "accessSync", 2))
    binding.set("statSync", realm.host_function(stat_sync, "statSync", 3))
    binding.set("lstatSync", realm.host_function(lstat_sync, "lstatSync", 3))
    binding.set("fstatSync", realm.host_function(fstat_sync, "fstatSync", 2))
    binding.set("readdirSync", realm.host_function(readdir_sync, "readdirSync", 3))
    binding.set("mkdirSync", realm.host_function(mkdir_sync, "mkdirSync", 3))
    binding.set("mkdtempSync", realm.host_function(mkdtemp_sync, "mkdtempSync", 1))
    binding.set("rmSync", realm.host_function(rm_sync, "rmSync", 3))
    binding.set("rmdirSync", realm.host_function(rmdir_sync, "rmdirSync", 1))
    binding.set("unlinkSync", realm.host_function(unlink_sync, "unlinkSync", 1))
    binding.set("renameSync", realm.host_function(rename_sync, "renameSync", 2))
    binding.set("copyFileSync", realm.host_function(copy_file_sync, "copyFileSync", 3))
    binding.set("realpathSync", realm.host_function(realpath_sync, "realpathSync", 2))
    binding.set("readlinkSync", realm.host_function(readlink_sync, "readlinkSync", 1))
    binding.set("symlinkSync", realm.host_function(symlink_sync, "symlinkSync", 2))
    binding.set("linkSync", realm.host_function(link_sync, "linkSync", 2))
    binding.set("chmodSync", realm.host_function(chmod_sync, "chmodSync", 2))
    binding.set("utimesSync", realm.host_function(utimes_sync, "utimesSync", 3))
    binding.set("truncateSync", realm.host_function(truncate_sync, "truncateSync", 2))
    binding.set(
        "ftruncateSync", realm.host_function(ftruncate_sync, "ftruncateSync", 2)
    )
    return binding
