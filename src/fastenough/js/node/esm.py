"""Node's ES module loader (js-node-esm) over ``js.api``'s module records.

The engine asks for one module at a time through the ``load_imported_module``
hook. The hook only resolves, reads and compiles, and never evaluates what it
made, so a module graph of any depth nests no host calls (the nesting rule of
``runtime.py``). The engine runs the graph; a CommonJS or built-in module is a
synthetic module whose evaluation step runs the CommonJS loader.

A module is one URL. Its source goes to ``loop.sources``, so that error
reports can show the line of a ``file:`` URL.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import fastenough.js.api as js
from fastenough.js.node import cjs_lexer
from fastenough.js.node.resolve import (
    EsmResolver,
    ResolveError,
    file_url,
    is_builtin,
    url_to_path,
)
from fastenough.utils.data_url import parse_data_url

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["EsmLoader"]

#: What the parser says of code that needs a module.
_MODULE_SYNTAX = ("module's top level", "'import.meta' is only allowed")

_DATA_FORMATS = {"text/javascript": "module", "application/json": "json"}


class EsmLoader:
    """The ES module loader and module map of one runtime."""

    #: The ``host_value`` of ``Module.load`` for a graph that ``require`` loads,
    #: and for the module that adds ``__esModule`` to one of the map.
    FOR_REQUIRE = "require"
    FOR_FACADE = "facade"

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.resolver = EsmResolver(runtime.module_resolver())
        #: The URL of the main module, when it is an ES module.
        self.main_url: str | None = None
        self._modules: dict[str, tuple[js.Module, str]] = {}
        #: Loads that failed, so that they fail again with the same error.
        self._failed: dict[str, Exception] = {}
        self._pending: tuple[js.Object, str] | None = None
        #: CommonJS modules whose synthetic module is being evaluated, which
        #: the engine does not show in their ``status``.
        self._running: set[str] = set()
        #: The ``package.json`` files warned about for having no ``type``.
        self._warned: set[str] = set()

    # The hooks ----------------------------------------------------------

    def load_hook(
        self,
        referrer: Any,
        specifier: str,
        attributes: dict[str, str],
        host_value: Any,
        finish: Any,
    ) -> js.Module:
        if host_value == self.FOR_FACADE:
            # A URL of the map, which need not name a file (``_compile``).
            return self._modules[specifier][0]
        url = self.resolve(specifier, self.base_url(referrer.url))
        if host_value == self.FOR_REQUIRE:
            self._check_cycle(url, specifier, referrer.url)
        return self.module_for(url, attributes)

    def _check_cycle(self, url: str, specifier: str, referrer_url: str) -> None:
        """What Node refuses while linking a graph for ``require``: an import
        of a module that is being evaluated, or of a CommonJS file that is
        running.
        """
        found = self._modules.get(url)
        if found is not None:
            if url not in self._running and found[0].status != "evaluating":
                return
            kind = "Module"
        else:
            if not url.startswith("file:") or self._format(url) != "commonjs":
                return
            loader = self.runtime.require_builtin("internal/modules/cjs/loader")
            running = loader.get("isExecuting")
            if not self.runtime.realm.call(running, None, url_to_path(url)):
                return
            kind = "CommonJS Module"
        if referrer_url.startswith("file:"):
            referrer_url = url_to_path(referrer_url)
        raise self._error(
            "ERR_REQUIRE_CYCLE_MODULE",
            f"Cannot import {kind} {specifier} in a cycle. (from {referrer_url})",
        )

    def import_meta(self, module: js.Module) -> dict[str, Any]:
        url = module.url
        assert url is not None
        realm = self.runtime.realm

        def resolve(specifier: Any = js.Undefined) -> str:
            if not isinstance(specifier, str):
                raise self._error(
                    "ERR_INVALID_ARG_TYPE", "specifier", "string", specifier
                )
            return self.resolve(specifier, url, missing_is_url=True)

        properties: dict[str, Any] = {}
        if url.startswith("file:"):
            path = url_to_path(url)
            properties["dirname"] = os.path.dirname(path)
            properties["filename"] = path
            properties["main"] = url == self.main_url
        properties["resolve"] = realm.host_function(resolve, "resolve", 1)
        properties["url"] = url
        return properties

    # Resolution ---------------------------------------------------------

    def base_url(self, referrer_url: str | None) -> str:
        """The URL specifiers are resolved against: a module's own, a CommonJS
        module's file, else (``-e``, the REPL) a file of ``cwd``.
        """
        url = referrer_url
        if url is not None:
            if url.startswith(("file:", "data:")):
                return url
            if os.path.isabs(url):
                return file_url(url)
        return file_url(os.path.join(self.runtime.cwd, url or "[eval]"))

    def resolve(
        self, specifier: str, base: str, *, missing_is_url: bool = False
    ) -> str:
        """The URL of ``specifier``, or a ``ThrowError`` with Node's error.
        With ``missing_is_url``, as ``import.meta.resolve``, a missing file or
        a directory gives its URL.
        """
        try:
            return self.resolver.resolve_import(specifier, base)
        except ResolveError as error:
            url = error.props.get("url")
            if missing_is_url and url is not None:
                return url
            message = error.message
            if error.code == "ERR_INVALID_FILE_URL_HOST":
                message = "linux"  # its message is the table's
            raise self._error(error.code, message, properties=error.props) from None

    # Modules ------------------------------------------------------------

    def module_for(
        self, url: str, attributes: dict[str, str] | None = None
    ) -> js.Module:
        """The module of ``url``, made on first use. Raises what the import
        fails with.
        """
        found = self._modules.get(url)
        if found is None:
            failed = self._failed.get(url)
            if failed is not None:
                raise failed
            format_ = self._format(url)
            self._check_attributes(url, format_, attributes or {})
            try:
                module, format_ = self._create(url, format_)
            except (js.ThrowError, js.ThrownError) as error:
                self._failed[url] = error
                raise
            self._modules[url] = module, format_
            return module
        module, format_ = found
        self._check_attributes(url, format_, attributes or {})
        return module

    def _format(self, url: str) -> str:
        if url.startswith("node:"):
            return "builtin"
        if url.startswith("data:"):
            try:
                mime = parse_data_url(url).mime_type.partition(";")[0]
            except ValueError:
                raise self._error("ERR_INVALID_URL", "Invalid URL") from None
            format_ = _DATA_FORMATS.get(mime)
            if format_ is None:
                raise self._error(
                    "ERR_UNKNOWN_MODULE_FORMAT",
                    f"Unknown module format: {mime} for URL {url}",
                )
            return format_
        if not url.startswith("file:"):
            scheme = urlsplit(url).scheme
            supported = (
                "file and data"
                if scheme in ("http", "https")
                else "file, data, and node"
            )
            raise self._error(
                "ERR_UNSUPPORTED_ESM_URL_SCHEME",
                f"Only URLs with a scheme in: {supported} are supported by the "
                f"default ESM loader. Received protocol '{scheme}:'",
            )
        path = url_to_path(url)
        try:
            format_ = self.resolver.esm_format(path)
        except ResolveError as error:
            raise self._error(error.code, error.message) from None
        if format_ is None:
            extension = os.path.splitext(path)[1]
            raise self._error(
                "ERR_UNKNOWN_FILE_EXTENSION",
                f'Unknown file extension "{extension}" for {path}',
            )
        if format_ == "addon":
            raise self._error("ERR_NOT_SUPPORTED_YET", f"A native addon ({path})")
        return format_

    def _check_attributes(
        self, url: str, format_: str, attributes: dict[str, str]
    ) -> None:
        kind = attributes.get("type")
        if kind is not None and kind != "json":
            raise self._error(
                "ERR_IMPORT_ATTRIBUTE_UNSUPPORTED",
                f'Import attribute "type" with value "{kind}" is not supported '
                f"in {url}",
            )
        if kind is None and format_ == "json":
            raise self._error(
                "ERR_IMPORT_ATTRIBUTE_MISSING",
                f'Module "{url}" needs an import attribute of "type: json"',
            )
        if kind == "json" and format_ != "json":
            raise self._error(
                "ERR_IMPORT_ATTRIBUTE_TYPE_INCOMPATIBLE",
                f'Module "{url}" is not of type "json"',
            )

    def _create(self, url: str, format_: str) -> tuple[js.Module, str]:
        """A new module and its format, which detection may change."""
        if format_ == "builtin":
            return self._builtin(url), format_
        if url.startswith("data:"):
            text = parse_data_url(url).body.decode("utf-8", "replace")
        else:
            text = self._read(url_to_path(url))
        if format_ == "commonjs":
            path = url_to_path(url)
            detected = self._probe(url, path, text)
            if detected is not None:
                return detected, "module"
            return self._commonjs(url, path, text), format_
        self.runtime.loop.sources[url] = text
        realm = self.runtime.realm
        if format_ == "json":
            try:
                return realm.create_json_module(text, url=url), format_
            except js.ThrownError as error:
                # Node names the file.
                if url.startswith("file:") and isinstance(error.value, js.Object):
                    path = url_to_path(url)
                    error.value.set("message", f"{path}: {error.message}")
                raise
        return self.compile(url, text), format_

    def compile(self, url: str, source: str) -> js.Module:
        """``source`` as an ES module, keeping where a syntax error is."""
        self.runtime.loop.sources[url] = source
        try:
            return self.runtime.realm.compile_module(source, url=url)
        except js.ThrownError as error:
            self.runtime.remember_syntax_error(error)
            raise

    def _read(self, path: str) -> str:
        try:
            with open(path, "rb") as file:
                data = file.read()
        except OSError as error:
            from fastenough.js.node.errors import throw_system_error

            throw_system_error(self.runtime, error, "open", path)
        return data.decode("utf-8", "replace").removeprefix("\ufeff")

    # Syntax detection ---------------------------------------------------

    def is_typeless(self, path: str) -> bool:
        """Whether the syntax of ``path`` decides what it is: ``.js`` (or no
        extension) with no ``type`` in its ``package.json``.
        """
        if os.path.splitext(path)[1] not in (".js", ""):
            return False
        try:
            return self.resolver.package_type(path) is None
        except ResolveError:
            return False

    def _probe(self, url: str, path: str, source: str) -> js.Module | None:
        """For an imported typeless file: its ES module, if it does not parse
        as CommonJS and does as a module. A CommonJS wrapper that compiles is
        kept for the CommonJS loader, so the file is parsed once.
        """
        if not self.is_typeless(path):
            return None
        wrapped = "//" + source[2:] if source.startswith("#!") else source
        try:
            compiled = self.runtime.compile_function(
                wrapped,
                url=path,
                parameters=(
                    "exports",
                    "require",
                    "module",
                    "__filename",
                    "__dirname",
                ),
            )
        except js.ThrownError as error:
            module = self.parse_if_module(url, source, error)
            if module is not None:
                self._warn_typeless(url, path)
            return module
        self.runtime.precompiled[path, source] = compiled
        return None

    def parse_if_module(
        self, url: str, source: str, failure: js.ThrownError
    ) -> js.Module | None:
        """``source``, which failed to parse as CommonJS with ``failure``, as
        an ES module; ``None`` if it is not one either. When the failure was
        over module syntax, the module's own syntax error is raised, as Node
        reports that one.
        """
        self.runtime.loop.sources[url] = source
        try:
            return self.runtime.realm.compile_module(source, url=url)
        except js.ThrownError as error:
            if not any(text in failure.message for text in _MODULE_SYNTAX):
                return None
            self.runtime.remember_syntax_error(error)
            raise error from None

    def add_source(self, path: str, source: str) -> None:
        """``source`` as the ES module of ``path``, unless there is one."""
        url = file_url(path)
        if url not in self._modules:
            self._modules[url] = self.compile(url, source), "module"

    def detect_required(self, path: str, source: str, failure: js.ThrownError) -> bool:
        """Whether ``require`` of ``path``, which failed to parse as CommonJS,
        loads it as an ES module; the module is then in the module map. As
        Node, without a warning. As ``parse_if_module``, raises the module's
        syntax error for a failure over module syntax.
        """
        url = file_url(path)
        found = self._modules.get(url)
        if found is not None:
            return found[1] == "module"
        module = self.parse_if_module(url, source, failure)
        if module is None:
            return False
        self._modules[url] = module, "module"
        return True

    def warn_not_module(self, path: str, source: str, failure: js.ThrownError) -> None:
        """Node's warning for a file that has to be CommonJS by its name or
        ``package.json``, did not parse, and looks like a module.
        """
        if not any(text in failure.message for text in _MODULE_SYNTAX):
            try:
                self.runtime.realm.compile_module(source, url=file_url(path))
            except js.ThrownError:
                return
        loader = self.runtime.require_builtin("internal/modules/cjs/loader")
        self.runtime.realm.call(loader.get("warnNotModule"), None, path)

    def detect_main(self, path: str, error: js.ThrownError) -> js.Module | None:
        """The main file as an ES module, when ``error`` says it did not
        parse as CommonJS and it is one.
        """
        value = error.value
        frames = self.runtime.syntax_frames(value)
        if not frames or frames[0].url != path or not self.is_typeless(path):
            return None
        url = file_url(path)
        module = self.parse_if_module(url, self._read(path), error)
        if module is None:
            return None
        self.main_url = url
        self._modules[url] = module, "module"
        self._warn_typeless(url, path)
        return module

    def _warn_typeless(self, url: str, path: str) -> None:
        """Node's warning, for a ``package.json`` without ``type`` outside
        ``node_modules``, once for each.
        """
        package = self.resolver.scope(os.path.dirname(path))
        if package is None or f"{os.sep}node_modules{os.sep}" in path:
            return
        if package.path in self._warned:
            return
        self._warned.add(package.path)
        message = (
            f"Module type of {url} is not specified and it doesn't parse as "
            "CommonJS.\nReparsing as ES module because module syntax was "
            "detected. This incurs a performance overhead.\n"
            f'To eliminate this warning, add "type": "module" to {package.path}.'
        )
        process = self.runtime.require_builtin("process")
        options = self.runtime.realm.evaluate_script("({})")
        options.set("code", "MODULE_TYPELESS_PACKAGE_JSON")
        self.runtime.realm.call(process.get("emitWarning"), process, message, options)

    # -e and standard input ----------------------------------------------

    def eval_url(self) -> str:
        return file_url(self.runtime.cwd).rstrip("/") + "/[eval1]"

    def run_eval(self, module: js.Module) -> None:
        """Run the code of ``-e`` or standard input as the entry module."""
        url = self.eval_url()
        self.main_url = url
        self.run_entry(module, url)

    def cannot_print(self) -> js.ThrownError:
        error = self._error(
            "ERR_EVAL_ESM_CANNOT_PRINT", "--print cannot be used with ESM input"
        )
        return _thrown(error.value)

    # CommonJS and built-ins ---------------------------------------------

    def _builtin(self, url: str) -> js.Module:
        # Only Node's own names: never an internal built-in.
        if not is_builtin(url):
            raise self._error("ERR_UNKNOWN_BUILTIN_MODULE", url, properties={})
        exports = self.runtime.require_builtin(url)
        keys = exports.keys()  # Object.keys, not a dict
        names = [n for n in keys if n != "default"]

        def evaluate(module: js.Module) -> None:
            module.set_export("default", exports)
            self._export(module, exports, names)

        return self.runtime.realm.create_synthetic_module(
            ["default", *names], evaluate, url=url
        )

    def _commonjs(self, url: str, path: str, source: str) -> js.Module:
        """A CommonJS file: ``default`` is ``module.exports``, and the names
        its scan finds are exported too.
        """
        names = [
            n
            for n in self._cjs_names(path, source)
            if n not in ("default", "module.exports")
        ]

        def evaluate(module: js.Module) -> None:
            realm = self.runtime.realm
            loader = self.runtime.require_builtin("internal/modules/cjs/loader")
            cjs = loader.get("Module")
            self._running.add(url)
            try:
                exports = realm.call(cjs.get("_load"), cjs, path, js.Null, False)
            finally:
                self._running.discard(url)
            module.set_export("default", exports)
            module.set_export("module.exports", exports)
            self._export(module, exports, names)

        return self.runtime.realm.create_synthetic_module(
            ["default", "module.exports", *names], evaluate, url=url
        )

    def _export(self, module: js.Module, value: Any, names: list[str]) -> None:
        """Set ``names`` from the properties of ``value``; one whose getter
        throws stays ``undefined``.
        """
        if not isinstance(value, js.Object):
            return
        for name in names:
            try:
                module.set_export(name, value.get(name))
            except js.ThrownError:
                pass

    def _cjs_names(self, path: str, source: str) -> list[str]:
        """What ``cjs_lexer`` finds in the file and in those it re-exports."""
        names: dict[str, None] = {}
        seen = {path}
        stack = [(path, source)]
        commonjs = self.runtime.module_resolver()
        while stack:
            path, source = stack.pop()
            found = cjs_lexer.scan(source)
            names.update(dict.fromkeys(found.names))
            for request in found.reexports:
                try:
                    target = commonjs.resolve_require(request, os.path.dirname(path))
                    if target.format != "commonjs" or target.path in seen:
                        continue
                    seen.add(target.path)
                    with open(target.path, "rb") as file:
                        text = file.read().decode("utf-8", "replace")
                except (ResolveError, OSError):
                    continue
                stack.append((target.path, text))
        return list(names)

    # The main module ----------------------------------------------------

    def run_main(self, filename: str) -> None:
        """Run ``filename`` as the program's ES module. What fails before the
        first ``await`` is raised as ``ThrownError``, as for a CommonJS main.
        """
        url = file_url(filename)
        self.main_url = url
        try:
            module = self.module_for(url)
        except js.ThrowError as error:
            raise _thrown(error.value) from None
        self.run_entry(module, url)

    def run_entry(self, module: js.Module, url: str) -> None:
        """Load, link and evaluate the program's entry module."""
        realm = self.runtime.realm
        unhandled = self.runtime.unhandled
        promise = module.load()
        if realm.promise_state(promise) == "rejected":
            unhandled.pop(promise, None)
            assert module.load_error is not None
            raise module.load_error
        module.link()
        promise = module.evaluate()
        if realm.promise_state(promise) == "pending":
            self._await_entry(module, promise, url)
        elif realm.promise_state(promise) == "rejected":
            unhandled.pop(promise, None)
            error = module.error
            assert error is not None
            raise error

    def _await_entry(self, module: js.Module, promise: js.Object, url: str) -> None:
        """An entry module with top-level ``await``: as in Node, its
        continuation runs before the first ``nextTick``, a failure is an
        uncaught exception that ``unhandledRejection`` does not see, and one
        that never settles ends the program with status 13.
        """
        realm = self.runtime.realm
        loop = self.runtime.loop

        def failed(reason: Any) -> None:
            error = module.error
            loop.uncaught(
                reason,
                error.frames if error is not None else (),
                origin="unhandledRejection",
            )

        attach = realm.evaluate_script(
            "(promise, failed) => { promise.then(undefined, failed); }",
            url="node:internal/modules/esm/attach",
        )
        realm.call(attach, None, promise, realm.host_function(failed, "failed", 1))
        self._pending = promise, url
        loop.at_end = self._unsettled
        self.runtime.agent.perform_microtask_checkpoint()

    def _unsettled(self) -> int | None:
        """What the loop asks when nothing is left to do: status 13 if the
        entry module still waits.
        """
        assert self._pending is not None
        promise, url = self._pending
        if self.runtime.realm.promise_state(promise) != "pending":
            return None
        self.runtime.stdout.flush()
        self.runtime.stderr.write(
            f"Warning: Detected unsettled top-level await at {url}\n\n\n"
        )
        self.runtime.stderr.flush()
        if self.runtime.loop.process is not None:
            process = self.runtime.require_builtin("process")
            if process.get("exitCode") in (js.Undefined, 0):
                process.set("exitCode", 13.0)
        return 13

    # Errors -------------------------------------------------------------

    def _error(
        self, code: str, *args: Any, properties: dict[str, str] | None = None
    ) -> js.ThrowError:
        errors = self.runtime.require_builtin("internal/errors")
        value = errors.get("codes").get(code).construct(*args)
        for key, item in (properties or {}).items():
            value.set(key, item)
        return js.ThrowError(value)


def _thrown(value: Any) -> js.ThrownError:
    message = value.get("message") if isinstance(value, js.Object) else str(value)
    return js.ThrownError(value, str(message))
