"""``internalBinding('modules')``: what the CommonJS loader cannot do in JS
(js-node-modules). Resolution, reading and compiling; every value crossing is
a string (or a function), so that the loader stays in JS and nothing here
recurses with the program.

``resolve`` answers ``"format\\0path"``, or for a failure a JSON object that
the loader turns into Node's error.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js
from fastenough.js.node.errors import throw_system_error
from fastenough.js.node.resolve import ResolveError, node_modules_paths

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
        ("lookupPaths", lookup_paths, 1),
        ("dirname", dirname, 1),
        ("join", join, 2),
        ("cwd", lambda: runtime.cwd, 0),
    ):
        binding.set(name, realm.host_function(function, name, length))
    return binding


def _invalid_config(runtime: Runtime, error: ResolveError) -> js.ThrowError:
    value = runtime.realm.global_object.get("Error").construct(error.message)
    value.set("code", error.code)
    return js.ThrowError(value)
