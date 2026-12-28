"""Agents (``sec-agents``): execution contexts, limits and the job queue."""

from __future__ import annotations

import logging
import sys
from collections import deque
from collections.abc import Callable, Generator
from typing import Any

from fastenough.js.api.errors import Terminated
from fastenough.js.api.limits import Limits
from fastenough.js.python.runtime import surrounding
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.errors import throw_range_error
from fastenough.utils.progress import ProgressEvent, _reporter

from .driver import drive

__all__ = ["Agent", "ExecutionContext", "JobContext"]

#: At most this many steps lie between two looks at whether to report progress.
REPORT_EVERY = 1000

_log = logging.getLogger("fastenough.js")

Job = Callable[[], Generator[Any, Any, Any]]


class ExecutionContext:
    """An execution context (``sec-execution-contexts``).

    ``function`` is ``None`` for a script's context and those the engine makes
    itself. The rest is set by evaluation: the environments, the
    ``ScriptRecord``, whether the code running is strict, the node last
    started that may throw (for stack frames) and the function declarations
    that Annex B also gives a ``var`` binding.
    """

    __slots__ = (
        "annex_b",
        "function",
        "lexical_environment",
        "node",
        "private_environment",
        "realm",
        "script",
        "strict",
        "variable_environment",
    )

    def __init__(self, function: Any, realm: Any) -> None:
        self.function = function
        self.realm = realm
        self.lexical_environment: Any = None
        self.variable_environment: Any = None
        self.private_environment: Any = None
        self.script: Any = None
        self.strict = False
        self.node: Any = None
        self.annex_b: Any = ()


class _ActiveJob:
    """A job queued while a script or module was active."""

    __slots__ = ("active", "job")

    def __init__(self, job: Job, active: Any) -> None:
        self.job = job
        self.active = active

    def __call__(self) -> Generator[Any, Any, Any]:
        return self.job()


class JobContext(ExecutionContext):
    """The context a job runs on. ``active`` is the script or module that was
    active when the job was queued (``sec-hostenqueuepromisejob``), which
    only ``import()`` can see. It is not ``script``, so that no stack frame
    names it, and a class of its own, so that calls do not pay for it.
    """

    __slots__ = ("active",)

    def __init__(self, realm: Any, active: Any) -> None:
        super().__init__(None, realm)
        self.active = active


def _log_error(error: BaseException) -> None:
    _log.error("uncaught exception in a JS job or host function", exc_info=error)


class Agent:
    """One heap, one microtask queue and one thread of execution.

    Only :meth:`interrupt` may be called from another thread. ``trace``, if
    set, is called before every step with the driver's stack (read it, do not
    change it; its last item is about to be resumed).
    """

    def __init__(
        self,
        limits: Limits | None = None,
        error_reporter: Callable[[BaseException], object] | None = None,
    ) -> None:
        self.limits = Limits() if limits is None else limits
        self.contexts: list[ExecutionContext] = []
        self._trace: Callable[[list[Any]], object] | None = None
        self._error_reporter = error_reporter or _log_error
        self._call_depth = 0
        self._run_depth = 0
        self._steps = 0
        self._check_at = sys.maxsize
        self._budget = sys.maxsize
        self._interrupted = False
        #: Why the outermost run in progress is stopping, once it is.
        self._abort: BaseException | None = None
        self._work: Any = None
        self._report_at = sys.maxsize
        self._microtasks: deque[tuple[Job, Any]] = deque()
        self._in_checkpoint = False
        #: The GlobalSymbolRegistry of ``Symbol.for`` (``sec-symbol.for``).
        self.symbol_registry: dict[str, Any] = {}

    @property
    def trace(self) -> Callable[[list[Any]], object] | None:
        return self._trace

    @trace.setter
    def trace(self, hook: Callable[[list[Any]], object] | None) -> None:
        self._trace = hook
        if hook is not None:
            self._check_at = 0

    # Execution contexts

    def push_context(self, function: Any, realm: Any) -> ExecutionContext:
        """Push a function's execution context; a ``RangeError`` when the
        call stack is full.
        """
        if self._call_depth >= self.limits.call_depth:
            raise throw_range_error("Maximum call stack size exceeded")
        self._call_depth += 1
        context = ExecutionContext(function, realm)
        self.contexts.append(context)
        return context

    def pop_context(self) -> None:
        self._call_depth -= 1
        self.contexts.pop()

    # Running

    def run(
        self,
        generator: Generator[Any, Any, Any],
        *,
        realm: Any,
        progress: Callable[[ProgressEvent], object] | None = None,
        resource: str | None = None,
    ) -> Any:
        """Drive ``generator`` with ``realm`` as the current realm.

        Raises ``JSThrow`` for an uncaught throw, ``Terminated``, or what the
        progress callback raised. ``progress`` is used by an outermost run
        only; nested runs report as part of it.
        """
        if self._run_depth > self.limits.nested_runs:
            generator.close()
            raise throw_range_error("Too many nested calls from host code", realm)
        outermost = self._run_depth == 0
        if outermost:
            self._begin(progress, resource)
        previous = surrounding.local.agent
        base = len(self.contexts)
        depth = self._call_depth
        self._run_depth += 1
        surrounding.local.agent = self
        self.contexts.append(ExecutionContext(None, realm))
        failure: BaseException | None = None
        try:
            if self._abort is not None:
                generator.close()
                raise self._abort
            result = drive(self, generator)
            # A nested run may have been terminated, and a host function may
            # have swallowed that; an interrupt may have come in the last step.
            if outermost and (self._abort is not None or self._interrupted):
                self._check(None)
            return result
        except BaseException as error:
            failure = error
            stopped = self._abort
            # A host function may have swallowed the termination, and the
            # script then thrown: the run was still terminated.
            if (
                outermost
                and stopped not in (None, error)
                and isinstance(error, Exception)
            ):
                failure = stopped
                raise stopped.with_traceback(None) from None
            raise
        finally:
            del self.contexts[base:]
            self._call_depth = depth
            self._run_depth -= 1
            surrounding.local.agent = previous
            if outermost:
                self._end(failure)

    def _begin(
        self,
        progress: Callable[[ProgressEvent], object] | None,
        resource: str | None,
    ) -> None:
        steps = self.limits.steps
        self._budget = sys.maxsize if steps is None else steps
        self._steps = 0
        self._abort = None
        reporter = _reporter(progress)
        self._work = None if reporter is None else reporter.start("script", resource)
        self._report_at = sys.maxsize if self._work is None else REPORT_EVERY
        self._schedule_check()

    def _end(self, failure: BaseException | None) -> None:
        work, self._work = self._work, None
        abort, self._abort = self._abort, None
        if abort is not None:
            # What the terminated script queued must not run later.
            self._interrupted = False
            self._microtasks.clear()
        if work is not None:
            # For a ``BaseException`` this forgets the work and sends nothing.
            work.__exit__(None if failure is None else type(failure), failure, None)

    def _schedule_check(self) -> None:
        self._check_at = min(self._budget + 1, self._report_at)
        # Read after the write: a flag set in between is not lost, since
        # ``interrupt`` sets the flag before it sets ``_check_at``.
        if self._interrupted or self._trace is not None:
            self._check_at = 0

    def _check(self, stack: list[Any] | None) -> None:
        """The slow part of the step check: stop, report progress, or call
        the trace hook.
        """
        if self._abort is None:
            try:
                if self._interrupted:
                    self._abort = Terminated("interrupted")
                elif self._steps > self._budget:
                    self._abort = Terminated("step budget exceeded")
                else:
                    if self._steps >= self._report_at:
                        self._report_at = self._steps + REPORT_EVERY
                        self._work.step(self._steps)
                    if self._trace is not None and stack is not None:
                        self._trace(stack)
            except BaseException as error:  # noqa: BLE001 - raised below
                self._abort = error
        if self._abort is not None:
            self._check_at = 0  # every later step, of any run, stops too
            raise self._abort.with_traceback(None)
        self._schedule_check()

    def charge(self, steps: int) -> None:
        """Count ``steps`` of work done outside the driver loop against the
        run's budget, such as the regular expression matcher's backtracking
        (its ``budget`` protocol).

        Raises ``Terminated`` (a ``BaseException``) as the step check would.
        Call it only inside a run.
        """
        self._steps += steps
        if self._steps >= self._check_at:
            self._check(None)

    def interrupt(self) -> None:
        """Stop the run in progress, or else the next one. Any thread."""
        self._interrupted = True
        self._check_at = 0

    def is_stopping(self, error: BaseException) -> bool:
        """Whether ``error`` ends the run, so that code which turns exceptions
        into data must let it pass.
        """
        return error is self._abort

    # Errors

    def set_error_reporter(
        self, reporter: Callable[[BaseException], object] | None
    ) -> None:
        """Where uncaught exceptions of jobs and host functions go; ``None``
        for the ``fastenough.js`` logger.
        """
        self._error_reporter = reporter or _log_error

    def report_error(self, error: BaseException) -> None:
        try:
            self._error_reporter(error)
        except Exception:  # noqa: BLE001 - a host's reporter
            _log.exception("the JS error reporter failed")
            _log_error(error)

    def thrown_exception(
        self, realm: Any, value: Any, frames: Any = None
    ) -> BaseException:
        """The exception that stands for an uncaught throw of ``value``."""
        return JSThrow(value)

    # The host's part of promises (``sec-jobcallback-records``,
    # ``sec-host-promise-rejection-tracker``). These are the specification's
    # defaults; an embedder's agent overrides them.

    def make_job_callback(self, callback: Any) -> Any:
        """``HostMakeJobCallback``: the ``[[HostDefined]]`` of a JobCallback."""
        return None

    def call_job_callback(
        self, host_defined: Any, callback: Any, this: Any, args: list[Any]
    ) -> Generator[Any, Any, Any]:
        """``HostCallJobCallback``."""
        # Imported here: the runtime modules import each other in a cycle.
        from fastenough.js.python.runtime import operations

        return operations.call(callback, this, args)

    def track_promise_rejection(self, promise: Any, operation: str) -> None:
        """``HostPromiseRejectionTracker``; ``operation`` is ``"reject"`` or
        ``"handle"``.
        """

    # Jobs

    def enqueue_job(self, job: Job, realm: Any) -> None:
        """Queue a microtask: ``job()`` returns a generator to drive with
        ``realm`` as the current realm.
        """
        # Imported here: the interpreter modules import each other in a cycle.
        from .dynamic_import import active_script_or_module

        if self.contexts:
            active = active_script_or_module(self)
            if active is not None:
                job = _ActiveJob(job, active)
        self._microtasks.append((job, realm))

    def perform_microtask_checkpoint(
        self, progress: Callable[[ProgressEvent], object] | None = None
    ) -> None:
        """Run queued jobs, those they queue too, until the queue is empty.

        The whole checkpoint is one run, with one step budget, so that jobs
        that queue jobs for ever are stopped. An uncaught throw goes to the
        error reporter and the next job runs. Called again from within a job,
        it does nothing.
        """
        if self._in_checkpoint or not self._microtasks:
            return
        self._in_checkpoint = True
        try:
            self.run(
                self._run_jobs(),
                realm=self._microtasks[0][1],
                progress=progress,
                resource="microtasks",
            )
        finally:
            self._in_checkpoint = False

    def _run_jobs(self) -> Generator[Any, Any, None]:
        queue = self._microtasks
        while queue:
            job, realm = queue.popleft()
            active = job.active if type(job) is _ActiveJob else None
            self.contexts.append(JobContext(realm, active))
            thrown = None
            try:
                yield job()
            except JSThrow as error:
                thrown = error
            finally:  # bookkeeping: must run on termination too
                self.contexts.pop()
            if thrown is not None:
                self.report_error(
                    self.thrown_exception(realm, thrown.value, thrown.frames)
                )

    # Modules

    def module_host(self) -> Any:
        """The ``ModuleHost`` of an ``import()`` that is not in module code;
        an embedder's agent overrides it.
        """
        # Imported here: the runtime modules import each other in a cycle.
        from fastenough.js.python.runtime.modules import ModuleHost

        return ModuleHost()
