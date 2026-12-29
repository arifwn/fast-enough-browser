"""One Node program: an agent, its realm, the built-in modules and the
bindings they call (ADR 0042).

The runtime uses only ``js.api``, so it runs on every engine. Node's
built-in modules are JS files in ``lib/`` (``lib/path.js`` is
``require('path')``, ``lib/internal/errors.js`` the internal
``internal/errors``), compiled on first use: the reference parser reads
about 1 MB a second, so nothing is loaded before something needs it.

Python does what JS cannot: file system calls, the clock, standard output.
That is a *binding*, an object of host functions that built-ins get with
``internalBinding(name)``; ``bindings/NAME.py`` makes it with
``create(runtime)``. Built-ins wrap bindings; programs never see them.

Nesting rule. A host function that evaluates JS which calls host functions
again stacks Python frames, and the engine stops that after about 18
levels. So whatever recurses with the program (``require`` inside a
module, a built-in requiring another) is JS: the host only compiles a
wrapper function and returns it, and JS calls it (``compile_function``,
``compileBuiltin`` in ``lib/internal/bootstrap.js``).

Strings cross ``js.api`` as Python ``str`` (the engine converts from UTF-16
code units; a lone surrogate stays one), and numbers as ``float``.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from importlib.resources import files
from typing import TYPE_CHECKING, Any, TextIO

import fastenough.js.api as js

from .loop import EventLoop
from .resolve import ResolveError, Resolver

if TYPE_CHECKING:
    from .esm import EsmLoader

__all__ = ["NODE_VERSION", "ProcessExit", "Runtime"]

#: The Node version whose behaviour ``js.node`` follows (``process.version``
#: without the ``v``). Move it on deliberately, with the expected outputs.
NODE_VERSION = "26.15.0"


_EVAL_GLOBALS = """(requireBuiltin, name) => {
  const define = (key, value) => Object.defineProperty(globalThis, key, {
    configurable: true, enumerable: false, writable: true, value,
  });
  let loader, module;
  const current = () => {
    loader ??= requireBuiltin('internal/modules/cjs/loader');
    return module ??= loader.makeEvalModule(name);
  };
  const getters = {
    require: () => (current(), loader.makeRequireFunction(module)),
    module: current,
    exports: () => current().exports,
  };
  for (const key of ['require', 'module', 'exports']) {
    Object.defineProperty(globalThis, key, {
      configurable: true,
      enumerable: false,
      get() {
        const value = getters[key]();
        define(key, value);
        return value;
      },
      set(value) { define(key, value); },
    });
  }
  define('__filename', name);
  define('__dirname', '.');
}
"""

_CRYPTO_WORD = re.compile(r"\bcrypto\b")

_BUILTIN_GLOBALS_JS = """(requireBuiltin, builtinModules) => {
  const define = Object.defineProperty;
  for (const name of builtinModules) {
    if (name.includes('/') || name === 'module' ||
        name === 'process' || name === 'console' || name === 'crypto') {
      continue;
    }
    define(globalThis, name, {
      configurable: true,
      enumerable: false,
      get() {
        const value = requireBuiltin(name);
        define(globalThis, name, {
          configurable: true, enumerable: false, writable: true, value,
        });
        return value;
      },
      set(value) {
        define(globalThis, name, {
          configurable: true, enumerable: false, writable: true, value,
        });
      },
    });
  }
}
"""


class ProcessExit(BaseException):
    """``process.exit(code)``: raised by a host function, it unwinds the
    whole program. A ``BaseException`` from a host function passes through
    the engine without running any JS ``catch`` or ``finally``, as in Node.
    """

    def __init__(self, code: int = 0) -> None:
        super().__init__(code)
        self.code = code


class Runtime:
    """An agent and realm with Node's built-ins.

    ``argv`` is ``process.argv`` from its second entry on (the script and
    its arguments), ``exec_argv`` the Node options before the script.
    ``cwd``, ``env`` and the three streams default to this process's; tests
    pass their own. Text streams take ``str`` (a lone surrogate is written
    as U+FFFD).
    """

    def __init__(
        self,
        *,
        engine: str = "python",
        argv: Sequence[str] = (),
        exec_argv: Sequence[str] = (),
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
        stderr: TextIO | None = None,
        limits: js.Limits | None = None,
    ) -> None:
        self.argv = list(argv)
        self.exec_argv = list(exec_argv)
        self.cwd = cwd if cwd is not None else os.getcwd()
        self.env = dict(env if env is not None else os.environ)
        self.stdin = stdin if stdin is not None else sys.stdin
        self.stdout = stdout if stdout is not None else sys.stdout
        self.stderr = stderr if stderr is not None else sys.stderr
        #: Rejected promises without a handler, in order (the loop reports
        #: them, or gives them to ``unhandledRejection``).
        self.unhandled: dict[Any, None] = {}
        self.hooks = js.HostHooks(
            promise_rejection_tracker=self._track,
            load_imported_module=self._load_module,
            get_import_meta_properties=self._import_meta,
            get_supported_import_attributes=lambda: ("type",),
        )
        self.agent = js.get_engine(engine).create_agent(limits=limits, hooks=self.hooks)
        self.realm = self.agent.create_realm()
        #: The realm's ``Error``, taken before a program can replace the global:
        #: what bindings build the errors they throw with.
        self.error_constructor: js.Object = self.realm.global_object.get("Error")
        self._bindings: dict[str, js.Object] = {}
        self._resolver: Resolver | None = None
        self._syntax_frames: dict[Any, Any] = {}
        self._esm: EsmLoader | None = None
        #: CommonJS wrappers compiled to find a file's format, by file name and
        #: source, for the loader to take (js-node-esm).
        self.precompiled: dict[tuple[str, str], js.Object] = {}
        self._internal = self._bootstrap()
        self.loop = EventLoop(self)
        self.agent.set_error_reporter(self.loop.report_error)

    # Bindings and built-ins -------------------------------------------

    def binding(self, name: str) -> js.Object:
        """The binding ``name``: ``bindings/NAME.py``'s ``create(self)``,
        made once.
        """
        found = self._bindings.get(name)
        if found is None:
            if not name.isidentifier():
                raise js.TypeError(f"No such binding: {name}")
            try:
                module = importlib.import_module(f"fastenough.js.node.bindings.{name}")
            except ModuleNotFoundError:
                raise js.TypeError(f"No such binding: {name}") from None
            found = self._bindings[name] = module.create(self)
        return found

    def require_builtin(self, name: str) -> Any:
        """The exports of built-in module ``name`` (``"path"``,
        ``"internal/errors"``), loaded on first use. For Python code that
        needs a built-in; JS uses ``require``.
        """
        return self.realm.call(self._internal.get("requireBuiltin"), None, name)

    def compile_function(
        self, source: str, *, url: str, parameters: Sequence[str]
    ) -> js.Object:
        """``source`` as the body of a function with ``parameters``, not
        called: CommonJS modules and built-ins are run this way. The body is
        parsed by itself, and lines and columns are ``source``'s own. A
        hashbang line is the caller's to remove. A ``ThrownError`` (a
        ``SyntaxError``) if it does not parse.
        """
        return self.realm.compile_function(parameters, source, url=url)

    def _builtin_source(self, name: str) -> str | None:
        parts = name.split("/")
        if not all(part.replace("_", "a").isalnum() for part in parts):
            return None
        resource = files("fastenough.js.node").joinpath("lib", *parts[:-1])
        resource = resource.joinpath(f"{parts[-1]}.js")
        if not resource.is_file():
            return None
        return resource.read_text(encoding="utf-8")

    def _bootstrap(self) -> js.Object:
        """Run ``lib/internal/bootstrap.js``; its internal object."""
        realm = self.realm

        def compile_builtin(name: Any) -> Any:
            source = self._builtin_source(name) if isinstance(name, str) else None
            if source is None:
                return None
            return self.compile_function(
                source,
                url=f"node:{name}",
                parameters=("exports", "require", "module", "internalBinding"),
            )

        def internal_binding(name: Any) -> Any:
            return self.binding(str(name))

        source = self._builtin_source("internal/bootstrap")
        assert source is not None
        start = self.compile_function(
            source,
            url="node:internal/bootstrap",
            parameters=("compileBuiltin", "internalBinding"),
        )
        return realm.call(
            start,
            None,
            realm.host_function(compile_builtin, "compileBuiltin", 1),
            realm.host_function(internal_binding, "internalBinding", 1),
        )

    # Running ------------------------------------------------------------

    def run_script(self, source: str, *, url: str) -> Any:
        """Run ``source`` as a classic script (``-e``, ``-p``, standard
        input); its completion value. As in Node, it has ``require``,
        ``module``, ``exports``, ``__filename`` (``url``) and ``__dirname``
        (``.``) as globals.
        """
        input_type, printing = self._eval_options()
        try:
            if input_type == "module":
                if printing:
                    raise self.esm_loader.cannot_print()
                if url != "[stdin]":
                    self.define_builtin_globals()
                self.esm_loader.run_eval(
                    self.esm_loader.compile(self.esm_loader.eval_url(), source)
                )
                return js.Undefined
            is_eval = url != "[stdin]"
            self._define_eval_globals(url)
            if is_eval:
                self.define_builtin_globals()
            try:
                if is_eval and _CRYPTO_WORD.search(source):
                    return self._eval_with_crypto(source, url=url, printing=printing)
                return self.realm.evaluate_script(source, url=url)
            except js.ThrownError as error:
                module = None
                if input_type is None and error.name == "SyntaxError":
                    module = self._detect_eval(source, url, error)
                if module is None:
                    raise
            if printing:
                raise self.esm_loader.cannot_print()
            # A module has no ``require`` and friends.
            for name in ("require", "module", "exports", "__filename", "__dirname"):
                self.realm.global_object.delete(name)
            self.esm_loader.run_eval(module)
            return js.Undefined
        except js.ThrownError as error:
            raise self._with_syntax_frames(error) from None

    def run_main(self, path: str) -> None:
        """Run the program's main file, resolved as ``node path`` resolves it:
        as an ES module or as CommonJS. ``argv[0]`` becomes its absolute name,
        as written, before anything runs.
        """
        request = os.path.normpath(os.path.join(self.cwd, path))
        self.argv[:1] = [request]
        try:
            found = self.module_resolver().resolve_require(request, self.cwd)
        except ResolveError:
            found = None  # the loader reports it
        try:
            if found is not None and self._is_es_module(found.path):
                self.esm_loader.run_main(found.path)
                return
            loader = self.require_builtin("internal/modules/cjs/loader")
            try:
                self.realm.call(loader.get("runMain"), None, request)
            except js.ThrownError as error:
                # A file with no type that only parses as a module is one.
                module = None
                if found is not None and error.value in self._syntax_frames:
                    module = self.esm_loader.detect_main(found.path, error)
                if module is None:
                    raise
                self.esm_loader.run_entry(module, module.url)
        except js.ThrownError as error:
            raise self._with_syntax_frames(error) from None

    def run_loop(self) -> int:
        """Run Node's event loop until there is nothing left to do; the exit
        status (``loop.py``).
        """
        return self.loop.run()

    # Host hooks ---------------------------------------------------------

    def _track(self, promise: Any, operation: str) -> None:
        if operation == "reject":
            self.unhandled[promise] = None
        else:
            self.unhandled.pop(promise, None)

    # Modules (js-node-modules) ------------------------------------------

    @property
    def internal(self) -> js.Object:
        """What ``lib/internal/bootstrap.js`` returns, for bindings."""
        return self._internal

    def module_resolver(self) -> Resolver:
        """The resolver of this program, which reads each ``package.json``
        once.
        """
        if self._resolver is None:
            self._resolver = Resolver()
        return self._resolver

    def remember_syntax_error(self, error: js.ThrownError) -> None:
        """Keep where a module did not parse: the frames are lost when the
        error passes through the loader.
        """
        self._syntax_frames[error.value] = error.frames

    def _with_syntax_frames(self, error: js.ThrownError) -> js.ThrownError:
        value = error.value
        if isinstance(value, js.Object) and value in self._syntax_frames:
            frames = self._syntax_frames[value]
            return js.ThrownError(value, error.message, frames, error.name)
        return error

    def _define_eval_globals(self, name: str) -> None:
        """``require``, ``module`` and the rest for ``-e`` code. The first
        two load the loader only when read.
        """
        define = self.realm.evaluate_script(
            _EVAL_GLOBALS, url="node:internal/eval_globals"
        )
        self.realm.call(define, None, self._internal.get("requireBuiltin"), name)

    # ES modules (js-node-esm) --------------------------------------------

    @property
    def esm_loader(self) -> EsmLoader:
        """The ES module loader, made on first use."""
        if self._esm is None:
            from .esm import EsmLoader

            self._esm = EsmLoader(self)
        return self._esm

    def _is_es_module(self, filename: str) -> bool:
        try:
            return self.module_resolver().esm_format(filename) == "module"
        except ResolveError:  # a bad package.json: CommonJS reports it
            return False

    def syntax_frames(self, value: Any) -> Any:
        """The frames of a module that did not parse (see
        ``remember_syntax_error``), or ``None``.
        """
        return self._syntax_frames.get(value) if isinstance(value, js.Object) else None

    def _eval_options(self) -> tuple[str | None, bool]:
        """``--input-type`` and whether this is ``-p``."""
        input_type, printing = None, False
        options = iter(self.exec_argv)
        for option in options:
            name, equals, value = option.partition("=")
            if name in ("-e", "--eval", "-p", "--print"):
                printing = printing or name in ("-p", "--print")
            if name in ("-e", "--eval", "-p", "--print", "--engine", "--input-type"):
                if not equals:
                    value = next(options, "")
                if name == "--input-type":
                    input_type = value
        return input_type, printing

    def _detect_eval(
        self, source: str, url: str, failure: js.ThrownError
    ) -> js.Module | None:
        """``source`` as a module, if it failed to parse as a script and is
        one.
        """
        try:
            self.compile_function(source, url=url, parameters=())
        except js.ThrownError:
            loader = self.esm_loader
            return loader.parse_if_module(loader.eval_url(), source, failure)
        return None  # it parsed, so the error is the running code's

    def _load_module(self, *arguments: Any) -> js.Module:
        return self.esm_loader.load_hook(*arguments)

    def _import_meta(self, module: js.Module) -> dict[str, Any]:
        return self.esm_loader.import_meta(module)

    # Built-in globals for -e/-p and REPL (js-node-web) ----------------

    def define_builtin_globals(self) -> None:
        """Define lazy non-enumerable built-in module globals on ``globalThis``,
        leaving ``globalThis.crypto`` as the Web Crypto object.
        """
        define = self.realm.evaluate_script(
            _BUILTIN_GLOBALS_JS, url="node:internal/builtin_globals"
        )
        self.realm.call(
            define,
            None,
            self._internal.get("requireBuiltin"),
            self._internal.get("builtinModules"),
        )

    def _eval_with_crypto(self, source: str, *, url: str, printing: bool) -> Any:
        """Evaluate ``-e`` / ``-p`` code with bare ``crypto`` bound to the
        ``crypto`` module while ``globalThis.crypto`` remains Web Crypto.
        """
        if printing:
            try:
                fn = self.compile_function(
                    f"return (\n{source}\n)", url=url, parameters=["crypto"]
                )
            except js.ThrownError as error:
                if error.name != "SyntaxError":
                    raise
                fn = self.compile_function(
                    f"return eval({json.dumps(source)})",
                    url=url,
                    parameters=["crypto"],
                )
        else:
            fn = self.compile_function(
                f"{{{source}\n}}", url=url, parameters=["crypto"]
            )
        return self.realm.call(fn, None, self.require_builtin("crypto"))


def host_function(
    runtime: Runtime, fn: Callable[..., Any], name: str, length: int = 0
) -> js.Object:
    """A shorthand for bindings: ``runtime.realm.host_function``."""
    return runtime.realm.host_function(fn, name, length)
