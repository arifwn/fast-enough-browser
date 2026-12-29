"""A test262 runner for any engine of ``js.api`` (ADRs 0040 and 0041).

It reads a checkout of test262 (``tools/fetch_test262.py`` makes one at
:data:`TEST262_COMMIT`), runs each test as test262's ``INTERPRETING.md`` says,
and compares the results with a file of expected failures grouped by cause.
Only ``js.api`` is used, so every engine runs the same way; the engine is the
:class:`Executor` (:class:`ApiExecutor` for a ``js.api`` engine).
:class:`ApiExecutor` does one harness helper itself (:mod:`.natives`).

A test flagged ``module`` is compiled as a module whose URL is its path in
the checkout. What a module or a script's ``import()`` asks for is loaded from
the checkout, relative to the importer (the test's own path for code with no
URL, such as ``$262.evalScript``'s), with one module map for each scenario.

A test runs in one or two *scenarios*: ``sloppy`` and ``strict`` (with
``"use strict";`` before the test's source), or one of them as its flags
say. Each scenario gets a new agent and realm, evaluates the harness files
(``assert.js``, ``sta.js``, ``doneprintHandle.js`` for async tests, then the
test's ``includes``) as separate scripts, then the test. A result is one of
:data:`OUTCOMES`:

- ``pass`` and ``fail``;
- ``unsupported``: the engine raised ``NotImplementedError`` (a feature it
  does not have yet, such as generators while they are not written);
- ``timeout``: the step budget or the time limit stopped the test;
- ``skip``: the runner does not run it (a feature after ES2025, a host
  capability ``$262`` lacks); skipped tests are not results of the
  engine, so they are never listed as expected failures.
"""

from __future__ import annotations

import posixpath
import re
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import natives

__all__ = [
    "OUTCOMES",
    "TEST262_COMMIT",
    "ApiExecutor",
    "Case",
    "Execution",
    "Executor",
    "ExpectedFailures",
    "Result",
    "Script",
    "compare",
    "find_tests",
    "parse_test",
    "run_test",
]

#: The test262 commit the expected failures are written for.
TEST262_COMMIT = "3bdf15a6e251c469fea90cc613486b84272785a7"

OUTCOMES = ("pass", "fail", "unsupported", "timeout", "skip")

#: Proposals after ES2025 that test262 tags with a feature name.
NOT_ES2025 = frozenset(
    "Temporal ShadowRealm decorators explicit-resource-management "  # noqa: SIM905
    "import-defer source-phase-imports source-phase-imports-module-source "
    "import-text import-bytes immutable-arraybuffer Array.fromAsync "
    "await-dictionary joint-iteration iterator-chunking iterator-includes "
    "iterator-sequencing Iterator.prototype.join upsert uint8array-base64 "
    "json-parse-with-source RegExp.escape Math.sumPrecise Error.isError "
    "Atomics.pause error-stack-accessor nonextensible-applies-to-private "
    "Intl.Era-monthcode legacy-regexp regexp-buffer-boundaries".split()
)

#: Host features ``$262`` does not provide.
HOST_FEATURES = frozenset(
    "host-gc-required IsHTMLDDA SharedArrayBuffer Atomics "  # noqa: SIM905
    "Atomics.waitAsync".split()
)

#: The directories of a checkout that the runner reads.
TEST_DIRECTORIES = ("test/language", "test/built-ins", "test/annexB")

_FRONT_MATTER = re.compile(r"/\*---(.*?)---\*/", re.DOTALL)
_ASYNC_DONE = "Test262:AsyncTestComplete"
_ASYNC_FAILURE = "Test262:AsyncTestFailure:"


def _yaml_list(header: str, key: str) -> tuple[str, ...]:
    """A YAML list, written inline (``[a, b]``) or one item per line."""
    match = re.search(
        rf"^{key}:[ \t]*(\[[^\]]*\]|(?:\n[ \t]+- .*)+)", header, re.MULTILINE
    )
    if not match:
        return ()
    text = match.group(1)
    if text.startswith("["):
        items = text[1:-1].split(",")
    else:
        items = [line.strip()[2:] for line in text.strip().splitlines()]
    return tuple(item.strip().strip("'\"") for item in items if item.strip())


def _yaml_mapping_field(header: str, key: str, name: str) -> str | None:
    block = re.search(rf"^{key}:[ \t]*\n((?:[ \t]+.*\n?)+)", header, re.MULTILINE)
    if not block:
        return None
    found = re.search(rf"^[ \t]+{name}:[ \t]*(\S+)", block.group(1), re.MULTILINE)
    return found.group(1) if found else None


@dataclass(frozen=True)
class Case:
    """One test file and what its front matter says."""

    path: str
    source: str
    flags: frozenset[str] = frozenset()
    includes: tuple[str, ...] = ()
    features: frozenset[str] = frozenset()
    negative_phase: str | None = None
    negative_type: str | None = None

    def scenarios(self) -> tuple[str, ...]:
        """``sloppy``, ``strict`` or both, as the flags say."""
        flags = self.flags
        if "module" in flags or "raw" in flags or "noStrict" in flags:
            return ("sloppy",)
        if "onlyStrict" in flags:
            return ("strict",)
        return ("sloppy", "strict")

    def skip_reason(self) -> str | None:
        """Why the runner does not run this test, or ``None``."""
        if "CanBlockIsTrue" in self.flags:
            return "CanBlockIsTrue"
        late = self.features & NOT_ES2025
        if late:
            return "feature " + min(late)
        host = self.features & HOST_FEATURES
        if host:
            return "host " + min(host)
        return None


def parse_test(path: str, source: str) -> Case:
    """Read the front matter of a test; ``path`` is relative to the checkout."""
    match = _FRONT_MATTER.search(source)
    header = match.group(1) if match else ""
    # Some tests are about CR and CRLF line endings, front matter included.
    header = header.replace("\r\n", "\n").replace("\r", "\n")
    return Case(
        path=path,
        source=source,
        flags=frozenset(_yaml_list(header, "flags")),
        includes=_yaml_list(header, "includes"),
        features=frozenset(_yaml_list(header, "features")),
        negative_phase=_yaml_mapping_field(header, "negative", "phase"),
        negative_type=_yaml_mapping_field(header, "negative", "type"),
    )


@dataclass(frozen=True)
class Script:
    """One script to evaluate: its source and the URL errors name. ``root``
    is the checkout, for the test itself, whose ``url`` is its path in it and
    what its imports are resolved against; ``module`` says it is a ``module``
    test.
    """

    source: str
    url: str
    root: Path | None = None
    module: bool = False


@dataclass
class Execution:
    """What an executor saw when it ran one scenario's scripts.

    ``error_name`` and ``message`` describe the uncaught JS exception, if
    any: ``error_name`` is the ``name`` of the thrown value's ``constructor``
    (test262 names the constructor, and ``Test262Error`` has no ``name``), or
    ``None`` for a thrown value without one. ``outcome`` is ``None`` when the scripts ran (with or without a
    JS exception), else ``"unsupported"``, ``"timeout"`` or ``"crash"`` (a
    Python exception from the engine, with its text in ``message``).
    ``output`` holds what the scripts passed to ``print``. ``phase`` is when
    a module test's exception was thrown (``parse``, ``resolution`` or
    ``runtime``), ``None`` for scripts.
    """

    threw: bool = False
    error_name: str | None = None
    message: str = ""
    outcome: str | None = None
    output: list[str] = field(default_factory=list)
    phase: str | None = None


class Executor(Protocol):
    """Runs a scenario's scripts in a new realm of a new agent."""

    def execute(self, scripts: list[Script], *, is_async: bool) -> Execution:
        """Evaluate ``scripts`` in order, stopping at the first exception;
        for an async test, then perform a microtask checkpoint.
        """
        ...


@dataclass(frozen=True)
class Result:
    """The result of one scenario of one test."""

    path: str
    scenario: str
    outcome: str
    message: str = ""

    @property
    def key(self) -> str:
        """``path [scenario]``, as the expected failures file lists it."""
        return f"{self.path} [{self.scenario}]"


def _read(path: Path) -> str:
    """A file's text exactly, line terminators included (``read_text``
    would turn CR LF into LF, and tests check that it is not).
    """
    return path.read_bytes().decode("utf-8")


class _Harness:
    """The harness files of a checkout, read once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._files: dict[str, str] = {}

    def script(self, name: str) -> Script:
        text = self._files.get(name)
        if text is None:
            text = _read(self.root / "harness" / name)
            self._files[name] = text
        return Script(text, f"harness/{name}")


_harnesses: dict[Path, _Harness] = {}


def _harness(root: Path) -> _Harness:
    found = _harnesses.get(root)
    if found is None:
        found = _harnesses[root] = _Harness(root)
    return found


def _scripts(test: Case, scenario: str, root: Path) -> list[Script]:
    module = "module" in test.flags
    if "raw" in test.flags:
        return [Script(test.source, test.path, root, module)]
    harness = _harness(root)
    names = ["assert.js", "sta.js"]
    if "async" in test.flags:
        names.append("doneprintHandle.js")
    names.extend(name for name in test.includes if name not in names)
    scripts = [harness.script(name) for name in names]
    source = test.source
    if scenario == "strict":
        source = '"use strict";\n' + source
    scripts.append(Script(source, test.path, root, module))
    return scripts


def _judge(test: Case, execution: Execution) -> tuple[str, str]:
    if execution.outcome is not None:
        outcome = "fail" if execution.outcome == "crash" else execution.outcome
        return outcome, execution.message
    if test.negative_phase is not None:
        if not execution.threw:
            return "fail", f"expected {test.negative_type}, nothing was thrown"
        if execution.phase not in (None, test.negative_phase):
            return "fail", (
                f"expected the error in the {test.negative_phase} phase, got "
                f"it in {execution.phase}: {execution.message}"
            )
        if execution.error_name != test.negative_type:
            return "fail", (
                f"expected {test.negative_type}, got "
                f"{execution.error_name}: {execution.message}"
            )
        return "pass", ""
    if execution.threw:
        return "fail", f"{execution.error_name}: {execution.message}"
    if "async" in test.flags:
        for line in execution.output:
            if line.startswith(_ASYNC_FAILURE):
                return "fail", line[len(_ASYNC_FAILURE) :]
        if _ASYNC_DONE not in execution.output:
            return "fail", "the async test did not finish"
    return "pass", ""


def run_test(root: Path, path: str, executor: Executor) -> list[Result]:
    """Run every scenario of the test at ``root / path``."""
    test = parse_test(path, _read(root / path))
    reason = test.skip_reason()
    if reason is not None:
        return [Result(path, scenario, "skip", reason) for scenario in test.scenarios()]
    results = []
    for scenario in test.scenarios():
        execution = executor.execute(
            _scripts(test, scenario, root), is_async="async" in test.flags
        )
        outcome, message = _judge(test, execution)
        results.append(Result(path, scenario, outcome, message))
    return results


def find_tests(root: Path, selections: Iterable[str] = ()) -> Iterator[str]:
    """The test files under ``root``, as paths relative to it, sorted.

    ``selections`` are files or directories relative to ``root`` (default:
    :data:`TEST_DIRECTORIES`). Fixture files (``*_FIXTURE.js``) are not tests.
    """
    for selection in selections or TEST_DIRECTORIES:
        target = root / selection
        if target.is_file():
            yield selection
            continue
        for found in sorted(target.rglob("*.js")):
            if not found.name.endswith("_FIXTURE.js"):
                yield found.relative_to(root).as_posix()


class ApiExecutor:
    """Runs scripts on an engine of ``js.api``, with ``$262`` and ``print``.

    Each execution has a new agent with a step budget of ``steps`` and a
    wall-clock limit of ``seconds`` (``agent.interrupt()`` from a timer).
    Unless ``original_harness``, ``buildString`` of ``regExpUtils.js`` is
    replaced by a host function (:mod:`.natives`).
    """

    def __init__(
        self,
        engine: Any,
        *,
        steps: int | None = 20_000_000,
        seconds: float = 120.0,
        original_harness: bool = False,
    ) -> None:
        self.engine = engine
        self.original_harness = original_harness
        self.steps = steps
        self.seconds = seconds

    def execute(self, scripts: list[Script], *, is_async: bool) -> Execution:
        from fastenough.js.api.errors import Terminated, ThrownError
        from fastenough.js.api.limits import Limits

        execution = Execution()
        modules = _ModuleLoader(scripts)
        agent = self.engine.create_agent(
            limits=Limits(steps=self.steps), hooks=modules.hooks()
        )
        agent.set_error_reporter(lambda error: None)
        timer = threading.Timer(self.seconds, agent.interrupt)
        timer.start()
        try:
            realm = agent.create_realm()
            _install_host(agent, realm, execution.output)
            modules.agent, modules.realm = agent, realm
            for script in scripts:
                if not script.module:
                    realm.evaluate_script(script.source, url=script.url)
                    self._replace_helpers(realm, script)
                else:
                    modules.run(script, execution)
            if is_async:
                agent.perform_microtask_checkpoint()
        except ThrownError as thrown:
            execution.threw = True
            execution.error_name = _constructor_name(thrown)
            execution.message = thrown.message
        except Terminated as stopped:
            execution.outcome = "timeout"
            execution.message = str(stopped)
        except NotImplementedError as missing:
            execution.outcome = "unsupported"
            execution.message = str(missing)
        except Exception as error:  # noqa: BLE001 - an engine bug is a result
            execution.outcome = "crash"
            execution.message = f"{type(error).__name__}: {error}"
        finally:
            timer.cancel()
        return execution

    def _replace_helpers(self, realm: Any, script: Script) -> None:
        if script.url != natives.REGEXP_UTILS or self.original_harness:
            return
        if natives.is_known_build_string(script.source):
            natives.install_build_string(realm)
        else:
            natives.warn_unknown()


class _ModuleLoader:
    """The module hooks of one scenario: imports, static and ``import()``,
    are files of the checkout, relative to the importer, kept in one module
    map by path and ``type``.
    """

    def __init__(self, scripts: list[Script]) -> None:
        test = next((s for s in reversed(scripts) if s.root is not None), None)
        self.root = None if test is None else test.root
        self.test_url = "" if test is None else test.url
        self.modules: dict[tuple[str, str], Any] = {}
        self.agent: Any = None
        self.realm: Any = None

    def hooks(self) -> Any:
        from fastenough.js.api.hooks import HostHooks

        if self.root is None:
            return None
        return HostHooks(
            load_imported_module=self.load,
            get_supported_import_attributes=lambda: ("type",),
        )

    def load(
        self,
        referrer: Any,
        specifier: str,
        attributes: dict[str, str],
        host_value: Any,
        finish: Any,
    ) -> Any:
        from fastenough.js.api import errors

        kind = attributes.get("type", "")
        if kind not in ("", "json"):
            raise errors.TypeError(f"Unsupported module type {kind!r}")
        base = referrer.url or self.test_url
        path = posixpath.normpath(posixpath.join(posixpath.dirname(base), specifier))
        module = self.modules.get((path, kind))
        if module is None:
            if not specifier.startswith(".") or path.startswith(".."):
                raise errors.TypeError(f"Cannot resolve module {specifier!r}")
            try:
                source = _read(self.root / path)
            except OSError:
                raise errors.TypeError(f"Cannot find module {specifier!r}") from None
            make = self.realm.create_json_module if kind else self.realm.compile_module
            module = self.modules[path, kind] = make(source, url=path)
        return module

    def run(self, script: Script, execution: Execution) -> None:
        """Load, link and evaluate the test, noting the phase of what it
        throws; then run the jobs, so that a top-level ``await`` finishes.
        """
        execution.phase = "parse"
        module = self.realm.compile_module(script.source, url=script.url)
        self.modules[script.url, ""] = module  # many tests import themselves
        execution.phase = "resolution"
        module.load()
        if module.load_error is not None:
            raise module.load_error
        module.link()
        execution.phase = "runtime"
        module.evaluate()
        self.agent.perform_microtask_checkpoint()
        if module.error is not None:
            raise module.error


def _constructor_name(thrown: Any) -> str | None:
    from fastenough.js.api.errors import ThrownError
    from fastenough.js.api.values import Object

    value = thrown.value
    if not isinstance(value, Object):
        return None
    try:
        name = value.get("constructor").get("name")
    except (ThrownError, AttributeError):
        return thrown.name
    return name if isinstance(name, str) else thrown.name


def _install_host(agent: Any, realm: Any, output: list[str]) -> None:
    """``print`` and ``$262`` (INTERPRETING.md, "Host-Defined Functions")."""
    global_object = realm.global_object

    def print_(*args: Any) -> None:
        output.append(" ".join(str(arg) for arg in args))

    global_object.set("print", realm.host_function(print_, "print", 1))
    global_object.set("$262", _make_262(agent, realm))


def _make_262(agent: Any, realm: Any) -> Any:
    from fastenough.js.api import errors

    host = realm.global_object.get("Object").construct()

    def create_realm() -> Any:
        other = agent.create_realm()
        _install_host(agent, other, [])
        return other.global_object.get("$262")

    def eval_script(source: Any) -> Any:
        return realm.evaluate_script(str(source))

    def detach_array_buffer(buffer: Any = None) -> None:
        try:
            realm.detach_array_buffer(buffer)
        except TypeError:
            raise errors.TypeError("not an ArrayBuffer") from None

    host.set("createRealm", realm.host_function(create_realm, "createRealm", 0))
    host.set(
        "detachArrayBuffer",
        realm.host_function(detach_array_buffer, "detachArrayBuffer", 1),
    )
    host.set("evalScript", realm.host_function(eval_script, "evalScript", 1))
    host.set("global", realm.global_object)
    return host


class ExpectedFailures:
    """The expected failures file: groups of ``path [scenario]`` lines, each
    under ``# `` comment lines that name the cause.

    :meth:`update` keeps every entry that still fails in its group, drops
    the ones that pass, and adds new failures under ``# Not sorted yet``.
    """

    UNSORTED = "Not sorted yet"

    def __init__(self, groups: list[tuple[str, list[str]]]) -> None:
        self.groups = groups

    @classmethod
    def read(cls, path: Path) -> ExpectedFailures:
        groups: list[tuple[str, list[str]]] = []
        if not path.exists():
            return cls(groups)
        comment: list[str] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                comment.append(line[1:].strip())
            elif line.strip():
                if comment or not groups:
                    groups.append(("\n".join(comment), []))
                    comment = []
                groups[-1][1].append(line.strip())
        return cls(groups)

    def keys(self) -> set[str]:
        return {key for _, keys in self.groups for key in keys}

    def update(self, failing: Iterable[str]) -> ExpectedFailures:
        failing = set(failing)
        groups = []
        seen: set[str] = set()
        for cause, keys in self.groups:
            kept = [key for key in keys if key in failing]
            seen.update(kept)
            if kept and cause != self.UNSORTED:
                groups.append((cause, kept))
        rest = sorted(failing - seen)
        if rest:
            groups.append((self.UNSORTED, rest))
        return ExpectedFailures(groups)

    def write(self, path: Path) -> None:
        lines: list[str] = []
        for cause, keys in self.groups:
            if lines:
                lines.append("")
            lines.extend(f"# {text}".rstrip() for text in cause.splitlines())
            lines.extend(sorted(keys))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def compare(
    results: Iterable[Result], expected: set[str]
) -> tuple[list[Result], list[Result]]:
    """The unexpected failures and the unexpected passes.

    A result that is not ``pass`` or ``skip`` is a failure.
    """
    surprises, fixed = [], []
    for result in results:
        if result.outcome == "skip":
            continue
        failed = result.outcome != "pass"
        if failed and result.key not in expected:
            surprises.append(result)
        elif not failed and result.key in expected:
            fixed.append(result)
    return surprises, fixed
