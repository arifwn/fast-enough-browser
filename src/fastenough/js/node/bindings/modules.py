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
        try:
            return resolver.format_of(os.path.join(runtime.cwd, filename))
        except ResolveError as error:
            raise _invalid_config(runtime, error) from None

    def read_file(filename: str) -> str:
        try:
            with open(os.path.join(runtime.cwd, filename), "rb") as file:
                data = file.read()
        except OSError as error:
            throw_system_error(runtime, error, "open", filename)
        return data.decode("utf-8", "replace").removeprefix("\ufeff")

    def compile_module(source: str, filename: str) -> Any:
        # Compiled already, to find the file's format (js-node-esm).
        ready = runtime.precompiled.pop((filename, source), None)
        if ready is not None:
            return ready
        if source.startswith("#!"):
            source = "//" + source[2:]
        try:
            return runtime.compile_function(
                source,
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
        ("compile", compile_module, 2),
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
    throw Node's error. The graph is evaluated from here, a host function, so
    a chain of ``require`` calls through ES modules nests host calls (the
    nesting rule), and the engine ends a long one with a ``RangeError``.
    """
    realm = runtime.realm
    #: The modules found to have top-level ``await``.
    waiting: set[str] = set()
    #: What ``require`` gives for a module with a default export.
    facades: dict[str, js.Object] = {}

    def silence(promise: Any) -> None:
        """Handle ``promise``, so that its rejection is not reported."""
        ignore = realm.evaluate_script(
            "(promise) => { promise.then(undefined, () => {}); }",
            url="node:internal/modules/cjs/silence",
        )
        realm.call(ignore, None, promise)

    def evaluate(module: js.Module) -> None:
        """Load, link and evaluate, all at once."""
        url = module.url
        assert url is not None
        if module.status in ("new", "unlinked"):
            promise = module.load()
            if realm.promise_state(promise) == "rejected":
                runtime.unhandled.pop(promise, None)
                raise _failure(runtime, module.load_error)
            module.link()
        promise = module.evaluate()
        state = realm.promise_state(promise)
        if state == "pending":
            # A top-level ``await``: what runs later is nobody's to catch.
            silence(promise)
            waiting.add(url)
        elif state == "rejected":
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
            evaluate(module)
            found = facades[url] = module.namespace
        return found

    def require_module(filename: str) -> Any:
        url = file_url(os.path.join(runtime.cwd, filename))
        module = runtime.esm_loader.module_for(url)
        status = module.status
        if status in ("linking", "evaluating"):
            return "cycle"
        if status == "evaluating-async" or url in waiting:
            return "async"
        evaluate(module)
        if url in waiting:
            return "async"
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
