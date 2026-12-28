"""``internalBinding('modules')``: what the CommonJS loader cannot do in JS
(js-node-modules). Resolution, reading and compiling; every value crossing is
a string (or a function), so that the loader stays in JS and nothing here
recurses with the program; ``requireModule`` alone runs the program (an ES
module graph) from the host.

``resolve`` answers ``"format\\0path"``, or for a failure a JSON object that
the loader turns into Node's error.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.js.node.errors import throw_system_error
from fastenough.js.node.resolve import ResolveError, file_url, node_modules_paths

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

__all__ = ["create"]


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")
    resolver = runtime.module_resolver()

    def resolve(
        request: str,
        parent_dir: str,
        parent_filename: str,
        option: str,
        joined: str,
        extensions: str,
    ) -> str:
        items = joined.split("\0") if joined else []
        directory = os.path.join(runtime.cwd, parent_dir)
        absolute = [os.path.join(runtime.cwd, item) for item in items]
        try:
            found = resolver.resolve_require(
                request,
                directory,
                parent_filename=parent_filename,
                paths=absolute if option == "paths" else None,
                lookup=absolute if option == "lookup" else None,
                extensions=extensions.split("\0"),
            )
        except ResolveError as error:
            return json.dumps(
                {
                    "code": error.code,
                    "message": error.message,
                    "stack": error.require_stack,
                    "props": error.props,
                }
            )
        return f"{found.format}\0{found.path}"

    def format_of(filename: str) -> str:
        """The format that the ``.js`` handler compiles ``filename`` as:
        ``"module"``, ``"commonjs"`` or ``""``, for the syntax to decide.
        """
        path = os.path.join(runtime.cwd, filename)
        extension = os.path.splitext(path)[1]
        if extension in (".cjs", ".mjs"):
            return "commonjs" if extension == ".cjs" else "module"
        if extension not in (".js", ""):
            return ""
        try:
            return resolver.package_type(path) or ""
        except ResolveError as error:
            raise _invalid_config(runtime, error) from None

    def read_file(filename: str) -> str:
        try:
            with open(os.path.join(runtime.cwd, filename), "rb") as file:
                data = file.read()
        except OSError as error:
            throw_system_error(runtime, error, "open", filename)
        return data.decode("utf-8", "replace").removeprefix("\ufeff")

    def compile_module(source: str, filename: str, format_: str, main: bool) -> Any:
        """The wrapper function; ``null`` for a file that only ``require(esm)``
        can load. ``format_`` is as ``format_of`` gives it. The main file's
        syntax is detected by ``Runtime.run_main``.
        """
        # Compiled already, to find the file's format (js-node-esm).
        ready = runtime.precompiled.pop((filename, source), None)
        if ready is not None:
            return ready
        if format_ == "module":  # ``_compile`` called with the text of one
            path = os.path.join(runtime.cwd, filename)
            runtime.esm_loader.add_source(path, source)
            return js.Null
        body = "//" + source[2:] if source.startswith("#!") else source
        try:
            return runtime.compile_function(
                body,
                url=filename,
                parameters=(
                    "exports",
                    "require",
                    "module",
                    "__filename",
                    "__dirname",
                ),
            )
        except js.ThrownError as error:
            path = os.path.join(runtime.cwd, filename)
            if format_ == "commonjs":
                runtime.esm_loader.warn_not_module(path, source, error)
            elif not (format_ or main) and runtime.esm_loader.detect_required(
                path, source, error
            ):
                return js.Null
            runtime.remember_syntax_error(error)
            raise

    require_module = _require_module(runtime)

    def lookup_paths(directory: str) -> str:
        return "\0".join(node_modules_paths(os.path.join(runtime.cwd, directory)))

    def dirname(path: str) -> str:
        return os.path.dirname(path) or "."

    def join(*parts: str) -> str:
        return os.path.normpath(os.path.join(*parts))

    binding.set("internal", runtime.internal)
    for name, function, length in (
        ("resolve", resolve, 6),
        ("format", format_of, 1),
        ("readFile", read_file, 1),
        ("compile", compile_module, 4),
        ("requireModule", require_module, 1),
        ("lookupPaths", lookup_paths, 1),
        ("dirname", dirname, 1),
        ("join", join, 2),
        ("cwd", lambda: runtime.cwd, 0),
    ):
        binding.set(name, realm.host_function(function, name, length))
    return binding


def _require_module(runtime: Runtime) -> Callable[[str], Any]:
    """``require()`` of an ES module, through the ES module loader.

    Gives the namespace object, or ``"async"`` or ``"cycle"`` for the loader to
    throw Node's error; nothing of the graph has run then. The graph is
    evaluated from here, a host function, so a chain of ``require`` calls
    through ES modules nests host calls (the nesting rule), and the engine
    ends a long one with a ``RangeError``.
    """
    realm = runtime.realm
    #: What ``require`` gives for a module with a default export.
    facades: dict[str, js.Object] = {}

    def link(module: js.Module, host_value: Any = None) -> None:
        """Load and link, if that has not been done."""
        if module.status in ("new", "unlinked"):
            promise = module.load(host_value)
            if realm.promise_state(promise) == "rejected":
                runtime.unhandled.pop(promise, None)
                raise _failure(runtime, module.load_error)
            module.link()

    def evaluate(module: js.Module) -> None:
        """Evaluate a linked graph without top-level ``await``, all at once."""
        promise = module.evaluate()
        if realm.promise_state(promise) == "rejected":
            runtime.unhandled.pop(promise, None)
            raise _failure(runtime, module.error)

    def facade(url: str) -> js.Object:
        """The namespace of ``url`` with ``__esModule`` added, live as Node's:
        a module of its own that exports the other's exports again.
        """
        found = facades.get(url)
        if found is None:
            source = json.dumps(url)
            module = realm.compile_module(
                f"export * from {source}; export {{ default }} from {source};"
                "export const __esModule = true;",
                url=url,
            )
            link(module, runtime.esm_loader.FOR_FACADE)
            evaluate(module)
            found = facades[url] = module.namespace
        return found

    def require_module(filename: str) -> Any:
        url = file_url(os.path.join(runtime.cwd, filename))
        loader = runtime.esm_loader
        module = loader.module_for(url)
        if module.status == "linking":
            return "cycle"
        link(module, loader.FOR_REQUIRE)
        # Before the status, as Node checks: also once it has been evaluated.
        if module.is_graph_async():
            return "async"
        if module.status == "evaluating":
            return "cycle"
        evaluate(module)
        namespace = module.namespace
        if (
            namespace.has("default")
            and not namespace.has("__esModule")
            and not namespace.has("module.exports")
        ):
            return facade(url)
        return namespace

    return require_module


def _failure(runtime: Runtime, error: js.ThrownError | None) -> js.ThrownError:
    """``error``, kept with where it was thrown for the report of an uncaught
    one.
    """
    assert error is not None
    runtime.remember_syntax_error(error)
    return error


def _invalid_config(runtime: Runtime, error: ResolveError) -> js.ThrowError:
    value = runtime.realm.global_object.get("Error").construct(error.message)
    value.set("code", error.code)
    return js.ThrowError(value)
