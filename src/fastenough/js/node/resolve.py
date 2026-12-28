"""Node 26.15.0's CommonJS module resolution (``require`` and
``require.resolve``), as "All together" in "Modules: CommonJS modules" and
"Modules: Packages" describe it.

Pure functions over a small file system interface (:class:`FileSystem`), with
no ``js`` import, so that they can be tested alone and reused by the ES module
resolver. A failure is a :class:`ResolveError`, which carries Node's code and
message; the CommonJS loader turns it into the JS error.

Differences from Node: ``NODE_PATH`` and the global folders
(``~/.node_modules`` and friends) are not searched, ``module-sync`` and
``node-addons`` are not among the default conditions (we cannot load what
they point to), and a ``package.json`` ``main`` that does not exist falls
back to ``index`` without Node's deprecation warning.

Nothing here recurses with the data: nested ``exports`` conditions and arrays
are walked with an explicit stack.
"""

from __future__ import annotations

import errno
import json
import os
import re
import stat
from collections.abc import Generator, Sequence
from dataclasses import dataclass, field
from functools import cmp_to_key
from typing import Any, Protocol
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

__all__ = [
    "BUILTIN_MODULES",
    "DEFAULT_CONDITIONS",
    "ESM_CONDITIONS",
    "PREFIX_ONLY_MODULES",
    "EsmResolver",
    "FileSystem",
    "OSFileSystem",
    "Resolution",
    "ResolveError",
    "Resolver",
    "file_url",
    "is_builtin",
    "node_modules_paths",
    "url_to_path",
]

#: Node's built-in module names, a copy of ``lib/internal/bootstrap.js``'s
#: (a test compares them).
BUILTIN_MODULES = frozenset(
    """assert assert/strict async_hooks buffer child_process cluster console
    constants crypto dgram diagnostics_channel dns dns/promises domain events
    fs fs/promises http http2 https inspector inspector/promises module net os
    path path/posix path/win32 perf_hooks process punycode querystring
    readline readline/promises repl stream stream/consumers stream/promises
    stream/web string_decoder sys timers timers/promises tls trace_events tty
    url util util/types v8 vm wasi worker_threads zlib""".split()  # noqa: SIM905
)
#: Names that are built-in only with the ``node:`` prefix.
PREFIX_ONLY_MODULES = frozenset(
    ("ffi", "sea", "sqlite", "test", "test/reporters"),
)

DEFAULT_CONDITIONS = ("require", "node", "default")

_EXTENSIONS = (".js", ".json", ".node")


def is_builtin(request: str) -> bool:
    """Whether ``request`` names a built-in module (``fs``, ``node:test``)."""
    if request.startswith("node:"):
        name = request[5:]
        return name in BUILTIN_MODULES or name in PREFIX_ONLY_MODULES
    return request in BUILTIN_MODULES


class ResolveError(Exception):
    """A failure as Node reports it. ``kind`` is ``"Error"`` or
    ``"TypeError"``, ``props`` more string properties of the JS error, and
    ``require_stack`` says that Node appends the require stack to the
    message and sets ``requireStack``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        kind: str = "Error",
        props: dict[str, str] | None = None,
        require_stack: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.kind = kind
        self.props = props or {}
        self.require_stack = require_stack


@dataclass(frozen=True, slots=True)
class Resolution:
    """What a request names. ``format`` is ``"builtin"``, ``"commonjs"``,
    ``"json"``, ``"module"`` or ``"addon"``; ``path`` is the built-in name as
    written, or the absolute real path of the file.
    """

    format: str
    path: str


class FileSystem(Protocol):
    """What the resolver needs of a file system."""

    def kind(self, path: str) -> str | None:
        """``"file"``, ``"dir"``, ``"loop"`` (of symbolic links) or ``None``
        (absent or unreadable).
        """

    def realpath(self, path: str) -> str: ...

    def read_bytes(self, path: str) -> bytes: ...


class OSFileSystem:
    """The real file system."""

    def kind(self, path: str) -> str | None:
        try:
            mode = os.stat(path).st_mode
        except OSError as error:
            return "loop" if error.errno == errno.ELOOP else None
        except ValueError:  # a NUL in the path
            return None
        return "dir" if stat.S_ISDIR(mode) else "file"

    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    def read_bytes(self, path: str) -> bytes:
        with open(path, "rb") as file:
            return file.read()


def node_modules_paths(start: str) -> list[str]:
    """``Module._nodeModulePaths``: the ``node_modules`` directories from
    ``start`` up, never ``node_modules/node_modules``.
    """
    current = os.path.abspath(start)
    found = []
    while True:
        parent = os.path.dirname(current)
        if os.path.basename(current) != "node_modules":
            found.append(os.path.join(current, "node_modules"))
        if parent == current:
            return found
        current = parent


def _is_relative(request: str) -> bool:
    return request in (".", "..") or request.startswith(("./", "../"))


def _directory_only(request: str) -> bool:
    return request in (".", "..") or request.endswith(("/", "/.", "/.."))


_PACKAGE_NAME = re.compile(
    r"^((?:@[^/\\%]+/)?[^./\\%][^/\\%]*)(/.*)?$",
    re.DOTALL,
)
_INVALID_SEGMENT = re.compile(
    r"(^|\\|/)((\.|%2e)(\.|%2e)?|(n|%6e)(o|%6f)(d|%64)(e|%65)(_|%5f)"
    r"(m|%6d)(o|%6f)(d|%64)(u|%75)(l|%6c)(e|%65)(s|%73))(\\|/|$)",
    re.IGNORECASE,
)
_ARRAY_INDEX = re.compile(r"(0|[1-9][0-9]{0,9})\Z")
_UNDEFINED = object()  # a target that no condition matched


def _is_array_index(key: str) -> bool:
    return bool(_ARRAY_INDEX.match(key)) and int(key) < 2**32 - 1


def _compare_pattern_keys(a: str, b: str) -> int:
    """``PATTERN_KEY_COMPARE``: the longer prefix first, then the longer key."""
    base_a = a.index("*") + 1
    base_b = b.index("*") + 1
    if base_a != base_b:
        return base_b - base_a
    return len(b) - len(a)


def _js_string(value: Any) -> str:
    """An invalid target as Node writes it in the message."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value).removesuffix(".0")
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _reject_constant(name: str) -> None:
    raise ValueError(name)


@dataclass
class _Package:
    """A read ``package.json``."""

    path: str
    data: dict[str, Any]

    @property
    def directory(self) -> str:
        return os.path.dirname(self.path)

    @property
    def exports(self) -> Any:
        value = self.data.get("exports")
        return value if isinstance(value, (str, list, dict)) else None

    @property
    def imports(self) -> Any:
        value = self.data.get("imports")
        return value if isinstance(value, dict) else None

    @property
    def type(self) -> str | None:
        value = self.data.get("type")
        return value if value in ("module", "commonjs") else None


@dataclass
class _Target:
    """The fixed parts of one ``exports``/``imports`` target resolution."""

    package: _Package
    key: str
    match: str | None  # what ``*`` stands for, or None
    subpath: str
    internal: bool  # ``imports`` rather than ``exports``
    base: str | None  # "imported from", or None
    conditions: Sequence[str]


@dataclass
class Resolver:
    """Resolves requests, reading each ``package.json`` once."""

    fs: FileSystem = field(default_factory=OSFileSystem)
    _packages: dict[str, _Package | ResolveError | None] = field(default_factory=dict)

    # package.json ----------------------------------------------------------

    def read_package(self, directory: str) -> _Package | None:
        """The ``package.json`` of ``directory``, or ``None``."""
        path = os.path.join(directory, "package.json")
        if path not in self._packages:
            self._packages[path] = self._load_package(path)
        found = self._packages[path]
        if isinstance(found, ResolveError):
            raise ResolveError(found.code, found.message)
        return found

    def _load_package(self, path: str) -> _Package | ResolveError | None:
        kind = self.fs.kind(path)
        if kind == "loop":
            return ResolveError(
                "ERR_INVALID_PACKAGE_CONFIG",
                f"Cannot read package config {path}: too many symbolic links "
                "encountered.",
            )
        if kind != "file":
            return None
        try:
            text = self.fs.read_bytes(path).decode("utf-8-sig", "replace")
            data = json.loads(text, parse_constant=_reject_constant)
            if not isinstance(data, dict):
                raise TypeError("not an object")
        except (OSError, TypeError, ValueError, RecursionError):
            return ResolveError(
                "ERR_INVALID_PACKAGE_CONFIG", f"Invalid package config {path}."
            )
        return _Package(path, data)

    def scope(self, directory: str) -> _Package | None:
        """The nearest ``package.json`` from ``directory`` up, stopping at a
        ``node_modules`` directory.
        """
        current = os.path.abspath(directory)
        while os.path.basename(current) != "node_modules":
            package = self.read_package(current)
            if package is not None:
                return package
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        return None

    def package_type(self, filename: str) -> str | None:
        """``type`` of the nearest ``package.json`` of ``filename``."""
        package = self.scope(os.path.dirname(filename))
        return package.type if package is not None else None

    def format_of(self, filename: str) -> str:
        """The format Node gives a file of this name."""
        extension = os.path.splitext(filename)[1]
        if extension == ".mjs":
            return "module"
        if extension == ".cjs":
            return "commonjs"
        if extension == ".json":
            return "json"
        if extension == ".node":
            return "addon"
        if extension == ".js" and self.package_type(filename) == "module":
            return "module"
        return "commonjs"

    # require ---------------------------------------------------------------

    def resolve_require(
        self,
        request: str,
        parent_dir: str,
        *,
        conditions: Sequence[str] = DEFAULT_CONDITIONS,
        paths: Sequence[str] | None = None,
        parent_filename: str | None = None,
        lookup: Sequence[str] | None = None,
        extensions: Sequence[str] = _EXTENSIONS,
    ) -> Resolution:
        """What ``require(request)`` in a module of ``parent_dir`` loads.
        ``paths`` is the ``paths`` option of ``require.resolve``, ``lookup``
        the ``node_modules`` directories to search for a bare request
        (``module.paths``; by default those above ``parent_dir``), and
        ``parent_filename`` the requiring file, for messages.
        """
        if is_builtin(request):
            return Resolution("builtin", request)
        parent_dir = os.path.abspath(parent_dir)
        imported_from = parent_filename or parent_dir
        if os.path.isabs(request):
            found = self._load(request, request, extensions)
        elif _is_relative(request):
            found = None
            for base in [parent_dir] if paths is None else paths:
                candidate = os.path.normpath(os.path.join(base, request))
                found = self._load(candidate, request, extensions)
                if found is not None:
                    break
        else:
            found = None
            if request.startswith("#"):
                found = self._imports(request, parent_dir, imported_from, conditions)
            if found is None:
                found = self._self_reference(
                    request, parent_dir, imported_from, conditions
                )
            if found is None:
                if paths is None:
                    if lookup is None:
                        lookup = node_modules_paths(parent_dir)
                else:
                    lookup = [d for p in paths for d in node_modules_paths(p)]
                found = self._load_node_modules(request, lookup, conditions, extensions)
        if found is None:
            raise ResolveError(
                "MODULE_NOT_FOUND",
                f"Cannot find module '{request}'",
                require_stack=True,
            )
        if not os.path.isabs(found):  # an ``imports`` target naming a built-in
            return Resolution("builtin", found)
        real = self.fs.realpath(found)
        return Resolution(self.format_of(real), real)

    def _load(
        self, candidate: str, request: str, extensions: Sequence[str]
    ) -> str | None:
        """``LOAD_AS_FILE`` then ``LOAD_AS_DIRECTORY`` of ``candidate``."""
        kind = self.fs.kind(candidate)
        if not _directory_only(request):
            if kind == "file":
                return candidate
            found = self._with_extensions(candidate, extensions)
            if found is not None:
                return found
        if kind == "dir":
            return self._load_directory(
                os.path.normpath(candidate), request, extensions
            )
        return None

    def _with_extensions(self, path: str, extensions: Sequence[str]) -> str | None:
        for extension in extensions:
            if self.fs.kind(path + extension) == "file":
                return path + extension
        return None

    def _load_directory(
        self, directory: str, request: str, extensions: Sequence[str]
    ) -> str | None:
        package = self.read_package(directory)
        main = package.data.get("main") if package is not None else None
        index = os.path.join(directory, "index")
        if not isinstance(main, str) or not main:
            return self._with_extensions(index, extensions)
        target = os.path.normpath(os.path.join(directory, main))
        found = (
            (target if self.fs.kind(target) == "file" else None)
            or self._with_extensions(target, extensions)
            or self._with_extensions(os.path.join(target, "index"), extensions)
            or self._with_extensions(index, extensions)
        )
        if found is None:
            assert package is not None
            raise ResolveError(
                "MODULE_NOT_FOUND",
                f"Cannot find module '{target}'. Please verify that the "
                'package.json has a valid "main" entry',
                props={"path": package.path, "requestPath": request},
            )
        return found

    def _load_node_modules(
        self,
        request: str,
        lookup: Sequence[str],
        conditions: Sequence[str],
        extensions: Sequence[str],
    ) -> str | None:
        name = _PACKAGE_NAME.match(request)
        for directory in lookup:
            if self.fs.kind(directory) != "dir":
                continue
            if name is not None:
                package = self.read_package(os.path.join(directory, name[1]))
                if package is not None and package.exports is not None:
                    url = self._exports(
                        package, "." + (name[2] or ""), None, conditions
                    )
                    return self._exact(url, package.directory)
            found = self._load(os.path.join(directory, request), request, extensions)
            if found is not None:
                return found
        return None

    def _exact(self, path: str, owner: str) -> str:
        """A target of ``exports`` or ``imports``: the file must be there.
        ``owner`` is what Node calls the error's ``path``.
        """
        if self.fs.kind(path) != "file":
            raise ResolveError(
                "MODULE_NOT_FOUND",
                f"Cannot find module '{path}'",
                props={"path": owner},
            )
        return path

    def _self_reference(
        self,
        request: str,
        parent_dir: str,
        imported_from: str,
        conditions: Sequence[str],
    ) -> str | None:
        package = self.scope(parent_dir)
        if package is None or package.exports is None:
            return None
        name = package.data.get("name")
        if not isinstance(name, str):
            return None
        if request != name and not request.startswith(name + "/"):
            return None
        subpath = "." + request[len(name) :]
        url = self._exports(package, subpath, imported_from, conditions)
        return self._exact(url, package.directory)

    # exports and imports ----------------------------------------------------

    def _exports(
        self,
        package: _Package,
        subpath: str,
        base: str | None,
        conditions: Sequence[str],
    ) -> str:
        """``PACKAGE_EXPORTS_RESOLVE``: the path ``subpath`` is exported as."""
        exports = package.exports
        if isinstance(exports, dict):
            dotted = [key.startswith(".") for key in exports]
            if any(dotted) and not all(dotted):
                raise ResolveError(
                    "ERR_INVALID_PACKAGE_CONFIG",
                    f'Invalid package config {package.path}. "exports" cannot '
                    "contain some keys starting with '.' and some not. The "
                    "exports object must either be an object of package subpath "
                    "keys or an object of main entry condition name keys only.",
                )
            if not any(dotted):
                exports = {".": exports}
        else:
            exports = {".": exports}
        found = self._match(exports, subpath, package, False, base, conditions)
        if found is None:
            where = f" imported from {base}" if base is not None else ""
            if subpath == ".":
                message = f'No "exports" main defined in {package.path}{where}'
            else:
                message = (
                    f"Package subpath '{subpath}' is not defined by \"exports\" "
                    f"in {package.path}{where}"
                )
            raise ResolveError("ERR_PACKAGE_PATH_NOT_EXPORTED", message)
        return found

    def _imports(
        self,
        request: str,
        parent_dir: str,
        imported_from: str,
        conditions: Sequence[str],
    ) -> str | None:
        """``PACKAGE_IMPORTS_RESOLVE``; ``None`` when the scope has no
        ``imports`` (the request is then an ordinary one).
        """
        package = self.scope(parent_dir)
        if package is None or package.imports is None:
            return None
        if request == "#":
            raise ResolveError(
                "ERR_INVALID_MODULE_SPECIFIER",
                f'Invalid module "{request}" is not a valid internal imports '
                f"specifier name imported from {imported_from}",
                kind="TypeError",
            )
        found = self._match(
            package.imports, request, package, True, imported_from, conditions
        )
        if found is None:
            raise ResolveError(
                "ERR_PACKAGE_IMPORT_NOT_DEFINED",
                f'Package import specifier "{request}" is not defined in package '
                f"{package.path} imported from {imported_from}",
                kind="TypeError",
            )
        return found if is_builtin(found) else self._exact(found, package.path)

    def _match(
        self,
        mapping: dict[str, Any],
        subpath: str,
        package: _Package,
        internal: bool,
        base: str | None,
        conditions: Sequence[str],
    ) -> str | None:
        """``PACKAGE_IMPORTS_EXPORTS_RESOLVE``."""
        key, match = subpath, None
        if subpath not in mapping or "*" in subpath or subpath.endswith("/"):
            patterns = sorted(
                (k for k in mapping if k.count("*") == 1),
                key=cmp_to_key(_compare_pattern_keys),
            )
            for key in patterns:
                prefix, trailer = key.split("*")
                if (
                    subpath.startswith(prefix)
                    and subpath != prefix
                    and (
                        not trailer
                        or (subpath.endswith(trailer) and len(subpath) >= len(key))
                    )
                ):
                    match = subpath[len(prefix) : len(subpath) - len(trailer)]
                    break
            else:
                return None
        where = _Target(package, key, match, subpath, internal, base, conditions)
        found = self._target(mapping[key], where)
        return None if found is _UNDEFINED else found

    def _target(self, target: Any, where: _Target) -> Any:
        """``PACKAGE_TARGET_RESOLVE`` over an explicit stack of the nested
        conditions and arrays.
        """
        stack = [self._resolve_target(target, where)]
        value: Any = None
        error: ResolveError | None = None
        while True:
            try:
                if error is not None:
                    thrown, error = error, None
                    step = stack[-1].throw(thrown)
                else:
                    step = stack[-1].send(value)
            except StopIteration as done:
                stack.pop()
                value = done.value
                if not stack:
                    return value
            except ResolveError as failed:
                stack.pop()
                if not stack:
                    raise
                error = failed
            else:
                stack.append(self._resolve_target(step, where))
                value = None

    def _resolve_target(self, target: Any, where: _Target) -> Generator[Any, Any, Any]:
        """One level of ``PACKAGE_TARGET_RESOLVE``: yields the nested targets
        it needs and returns a path, ``None`` or ``_UNDEFINED``.
        """
        if isinstance(target, str):
            return self._string_target(target, where)
        if isinstance(target, dict):
            if any(_is_array_index(key) for key in target):
                raise ResolveError(
                    "ERR_INVALID_PACKAGE_CONFIG",
                    f'Invalid package config {where.package.path}. "exports" '
                    "cannot contain numeric property keys.",
                )
            for key, value in target.items():
                if key == "default" or key in where.conditions:
                    found = yield value
                    if found is not _UNDEFINED:
                        return found
            return _UNDEFINED
        if isinstance(target, list):
            if not target:
                return None
            last: ResolveError | None = None
            for item in target:
                try:
                    found = yield item
                except ResolveError as failed:
                    if failed.code != "ERR_INVALID_PACKAGE_TARGET":
                        raise
                    last = failed
                    continue
                if found is _UNDEFINED:
                    continue
                if found is None:
                    last = None
                    continue
                return found
            if last is not None:
                raise last
            return None
        if target is None:
            return None
        raise self._invalid_target(target, where)

    def _string_target(self, target: str, where: _Target) -> str:
        package = where.package
        if not target.startswith("./"):
            # ``imports`` may name another package; anything that is a path or
            # a URL is wrong.
            if (
                where.internal
                and not target.startswith(("../", "/"))
                and not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target)
            ):
                if where.match is not None:
                    target = target.replace("*", where.match)
                return self._package_resolve(target, where)
            raise self._invalid_target(target, where)
        if _INVALID_SEGMENT.search(target[2:]):
            raise self._invalid_target(target, where)
        if where.match is not None:
            if _INVALID_SEGMENT.search(where.match):
                side = "imports" if where.internal else "exports"
                from_ = f" imported from {where.base}" if where.base else ""
                raise ResolveError(
                    "ERR_INVALID_MODULE_SPECIFIER",
                    f'Invalid module "{where.subpath}" request is not a valid '
                    f'match in pattern "{where.key}" for the "{side}" resolution '
                    f"of {package.path}{from_}",
                    kind="TypeError",
                )
            target = target.replace("*", where.match)
        relative = target[2:].split("?")[0].split("#")[0]
        if re.search(r"%2f|%5c", relative, re.IGNORECASE):
            url = "file://" + quote(package.directory) + "/" + target[2:]
            raise ResolveError(
                "ERR_INVALID_MODULE_SPECIFIER",
                f'Invalid module "{url}" must not include encoded "/" or "\\" '
                "characters",
                kind="TypeError",
            )
        return os.path.normpath(os.path.join(package.directory, unquote(relative)))

    def _invalid_target(self, target: Any, where: _Target) -> ResolveError:
        text = _js_string(target)
        side = "imports" if where.internal else "exports"
        relative = not where.internal and bool(text) and not text.startswith("./")
        suffix = '; targets must start with "./"' if relative else ""
        base = f" imported from {where.base}" if where.base else ""
        path = where.package.path
        if where.key == "." and not where.internal:
            message = (
                f'Invalid "exports" main target "{text}" defined in the package '
                f"config {path}{base}{suffix}"
            )
        else:
            message = (
                f'Invalid "{side}" target "{text}" defined for \'{where.key}\' '
                f"in the package config {path}{base}{suffix}"
            )
        return ResolveError("ERR_INVALID_PACKAGE_TARGET", message)

    def _package_resolve(self, request: str, where: _Target) -> str:
        """A bare ``imports`` target, resolved as an ES module specifier
        is: no extensions are tried, except for a package's ``main``.
        """
        if is_builtin(request):
            return request
        name = _PACKAGE_NAME.match(request)
        base = where.base or where.package.directory
        if name is None:
            raise ResolveError(
                "ERR_INVALID_MODULE_SPECIFIER",
                f'Invalid module "{request}" is not a valid package name '
                f"imported from {base}",
                kind="TypeError",
            )
        subpath = "." + (name[2] or "")
        own = self.scope(where.package.directory)
        if (
            own is not None
            and own.exports is not None
            and own.data.get("name") == name[1]
        ):
            return self._exports(own, subpath, where.base, where.conditions)
        for directory in node_modules_paths(where.package.directory):
            root = os.path.join(directory, name[1])
            if self.fs.kind(root) != "dir":
                continue
            package = self.read_package(root)
            if package is not None and package.exports is not None:
                return self._exports(package, subpath, where.base, where.conditions)
            if subpath == ".":
                found = self._load_directory(root, request, _EXTENSIONS)
                if found is not None:
                    return found
            return os.path.normpath(os.path.join(root, subpath))
        # Node names the request as written here, without a require stack.
        raise ResolveError("MODULE_NOT_FOUND", f"Cannot find module '{where.subpath}'")


# ES modules (js-node-esm) -----------------------------------------------
#
# Node's ``ESM_RESOLVE`` ("Modules: ECMAScript modules", "Resolution
# algorithm specification"). Modules are URLs. The ``package.json`` reading
# and the ``exports``/``imports`` matching are the CommonJS resolver's.

ESM_CONDITIONS = ("node", "import", "default")

#: What a ``pathToFileURL`` of Node leaves unencoded, besides letters, digits
#: and ``-._``.
_URL_SAFE = "/!$&'()*+,;=:@"
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_ENCODED_SEPARATOR = re.compile(r"%2f|%5c", re.IGNORECASE)


def file_url(path: str) -> str:
    """``pathToFileURL(path).href`` of an absolute path."""
    quoted = quote(os.fsencode(path), safe=_URL_SAFE)
    return "file://" + quoted.replace("~", "%7E")


def url_to_path(url: str) -> str:
    """The path of a ``file:`` URL."""
    return os.fsdecode(unquote(urlsplit(url).path, errors="surrogateescape"))


def _shown(url: str) -> str:
    """A module as Node names it in messages."""
    return url_to_path(url) if url.startswith("file:") else url


def _join_url(base: str, reference: str) -> str:
    """``new URL(reference, base).href`` for a ``file:`` base and a reference
    that is a path.
    """
    reference = reference.replace("\\", "/")
    joined = urlsplit(urljoin(base, reference))
    if joined.netloc not in ("", "localhost"):
        raise ResolveError(
            "ERR_INVALID_FILE_URL_HOST",
            'File URL host must be "localhost" or empty on linux',
            kind="TypeError",
        )
    path = quote(joined.path, safe=_URL_SAFE + "%[]|^~")
    path = re.sub(r"[\[\]|^~]", lambda m: f"%{ord(m[0]):02X}", path)
    return urlunsplit(("file", "", path, joined.query, joined.fragment))


class EsmResolver(Resolver):
    """``import``'s resolution. It shares its ``package.json`` cache with the
    program's CommonJS resolver.
    """

    def __init__(self, commonjs: Resolver) -> None:
        super().__init__(commonjs.fs, commonjs._packages)
        self.commonjs = commonjs

    def resolve_import(
        self,
        specifier: str,
        parent_url: str,
        *,
        conditions: Sequence[str] = ESM_CONDITIONS,
    ) -> str:
        """The URL ``specifier`` names in the module ``parent_url``. A failure
        is a :class:`ResolveError`; for a missing file or a directory it has
        the URL in ``props["url"]``.
        """
        try:
            return self._resolve_import(specifier, parent_url, conditions)
        except ResolveError as error:
            if error.code != "ERR_INVALID_PACKAGE_CONFIG":
                raise
            where = f' while importing "{specifier}" from {_shown(parent_url)}'
            message = error.message.removesuffix(".") + where + "."
            raise ResolveError(error.code, message) from None

    def _resolve_import(
        self, specifier: str, parent_url: str, conditions: Sequence[str]
    ) -> str:
        if specifier.startswith("data:"):
            return specifier
        if is_builtin(specifier) or specifier.startswith("node:"):
            return specifier if specifier.startswith("node:") else "node:" + specifier
        relative = specifier.startswith("/") or _is_relative(specifier)
        if not relative and _SCHEME.match(specifier):
            if specifier[:5].lower() != "file:":
                if re.fullmatch(r"https?://[^/?#]+", specifier):
                    return specifier + "/"
                return specifier
            return self._finalize(
                _join_url("file:///", specifier[5:]), parent_url, specifier
            )
        if not parent_url.startswith("file:"):
            raise ResolveError(
                "ERR_UNSUPPORTED_RESOLVE_REQUEST",
                f'Failed to resolve module specifier "{specifier}" from '
                f'"{parent_url}": Invalid relative URL or base scheme is not '
                "hierarchical.",
                kind="TypeError",
            )
        base = _shown(parent_url)
        directory = os.path.dirname(url_to_path(parent_url))
        if relative:
            url = _join_url(parent_url, specifier)
        elif specifier.startswith("#"):
            found = self._import_map(specifier, directory, base, conditions)
            if not os.path.isabs(found):
                return "node:" + found.removeprefix("node:")
            url = file_url(found)
        else:
            found = self._import_package(specifier, directory, base, conditions)
            if not os.path.isabs(found):
                return "node:" + found.removeprefix("node:")
            url = file_url(found)
        return self._finalize(url, parent_url, specifier)

    def _finalize(self, url: str, parent_url: str, specifier: str) -> str:
        """``finalizeResolution``: the file must be there; the URL of its real
        path.
        """
        parts = urlsplit(url)
        base = _shown(parent_url)
        if _ENCODED_SEPARATOR.search(parts.path):
            raise ResolveError(
                "ERR_INVALID_MODULE_SPECIFIER",
                f'Invalid module "{parts.path}" must not include encoded "/" or '
                f'"\\" characters imported from {base}',
                kind="TypeError",
            )
        path = url_to_path(url)
        kind = self.fs.kind(path)
        if kind == "dir":
            code = "ERR_UNSUPPORTED_DIR_IMPORT"
            message = (
                f"Directory import '{path}' is not supported resolving ES "
                f"modules imported from {base}"
            )
        elif kind != "file":
            code = "ERR_MODULE_NOT_FOUND"
            message = f"Cannot find module '{path}' imported from {base}"
        else:
            real = file_url(self.fs.realpath(path))
            return urlunsplit(
                ("file", "", urlsplit(real).path, parts.query, parts.fragment)
            )
        hint = self._hint(specifier, parent_url)
        if hint is not None:
            message += f'\nDid you mean to import "{hint}"?'
        raise ResolveError(code, message, props={"url": url})

    def _hint(self, specifier: str, parent_url: str) -> str | None:
        """What ``require`` would have found, as a specifier."""
        if not parent_url.startswith("file:") or _SCHEME.match(specifier):
            return None
        directory = os.path.dirname(url_to_path(parent_url))
        try:
            found = self.commonjs.resolve_require(specifier, directory)
        except ResolveError:
            return None
        if found.format == "builtin":
            return None
        if specifier.startswith("/") or _is_relative(specifier):
            hint = os.path.relpath(found.path, self.fs.realpath(directory))
            return hint if hint.startswith("../") else "./" + hint
        _, separator, rest = found.path.rpartition("/node_modules/")
        return rest if separator else None

    def _import_map(
        self,
        specifier: str,
        directory: str,
        base: str,
        conditions: Sequence[str],
    ) -> str:
        """``PACKAGE_IMPORTS_RESOLVE``."""
        if specifier == "#":
            raise ResolveError(
                "ERR_INVALID_MODULE_SPECIFIER",
                f'Invalid module "{specifier}" is not a valid internal imports '
                f"specifier name imported from {base}",
                kind="TypeError",
            )
        package = self.scope(directory)
        if package is not None and package.imports is not None:
            found = self._match(
                package.imports, specifier, package, True, base, conditions
            )
            if found is not None:
                return found
        where = f" in package {package.path}" if package is not None else ""
        raise ResolveError(
            "ERR_PACKAGE_IMPORT_NOT_DEFINED",
            f'Package import specifier "{specifier}" is not defined{where} '
            f"imported from {base}",
            kind="TypeError",
        )

    def _import_package(
        self,
        specifier: str,
        directory: str,
        base: str,
        conditions: Sequence[str],
    ) -> str:
        """``PACKAGE_RESOLVE``: a path (not yet checked) or a built-in name."""
        name = _PACKAGE_NAME.match(specifier)
        if name is None or (specifier.startswith("@") and "/" not in specifier):
            raise ResolveError(
                "ERR_INVALID_MODULE_SPECIFIER",
                f'Invalid module "{specifier}" is not a valid package name '
                f"imported from {base}",
                kind="TypeError",
            )
        subpath = "." + (name[2] or "")
        own = self.scope(directory)
        if (
            own is not None
            and own.exports is not None
            and own.data.get("name") == name[1]
        ):
            return self._exports(own, subpath, base, conditions)
        for modules in node_modules_paths(directory):
            root = os.path.join(modules, name[1])
            if self.fs.kind(root) != "dir":
                continue
            package = self.read_package(root)
            if package is not None and package.exports is not None:
                return self._exports(package, subpath, base, conditions)
            if subpath == ".":
                return self._legacy_main(root, base)
            return root + name[2]
        raise ResolveError(
            "ERR_MODULE_NOT_FOUND",
            f"Cannot find package '{name[1]}' imported from {base}",
        )

    def _legacy_main(self, root: str, base: str) -> str:
        """``legacyMainResolve``: ``main``, then ``index``."""
        package = self.read_package(root)
        main = package.data.get("main") if package is not None else None
        candidates = []
        if isinstance(main, str) and main:
            target = os.path.normpath(os.path.join(root, main))
            candidates = [
                target,
                *(target + extension for extension in _EXTENSIONS),
                *(os.path.join(target, "index" + e) for e in _EXTENSIONS),
            ]
        candidates += [os.path.join(root, "index" + e) for e in _EXTENSIONS]
        for candidate in candidates:
            if self.fs.kind(candidate) == "file":
                return candidate
        raise ResolveError(
            "ERR_MODULE_NOT_FOUND",
            f"Cannot find package '{os.path.join(root, 'index.js')}' imported "
            f"from {base}",
        )

    def _package_resolve(self, request: str, where: _Target) -> str:
        """A bare target of ``imports``."""
        if is_builtin(request):
            return request
        base = where.base or where.package.directory
        return self._import_package(
            request, where.package.directory, base, where.conditions
        )

    def esm_format(self, filename: str) -> str | None:
        """``ESM_FILE_FORMAT``: ``"module"``, ``"commonjs"``, ``"json"``,
        ``"addon"`` or ``None`` for an unknown extension.
        """
        extension = os.path.splitext(filename)[1]
        fixed = {
            ".mjs": "module",
            ".cjs": "commonjs",
            ".json": "json",
            ".node": "addon",
        }
        if extension in fixed:
            return fixed[extension]
        if extension not in (".js", ""):
            return None
        return "module" if self.package_type(filename) == "module" else "commonjs"
