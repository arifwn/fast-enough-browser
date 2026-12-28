"""Modules in ``js.api`` (``docs/modules/js.md``, "Modules").

A host makes modules with :meth:`~.engine.Realm.compile_module`,
:meth:`~.engine.Realm.create_json_module` and
:meth:`~.engine.Realm.create_synthetic_module`, and resolves what they import
through the :attr:`~.hooks.HostHooks.load_imported_module` hook. Each step is
a method: ``load``, then ``link``, then ``evaluate``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from fastenough.utils.progress import ProgressEvent

from .errors import ThrownError
from .values import Object

if TYPE_CHECKING:
    from .engine import Realm

__all__ = ["Module", "ModuleRequest", "Script"]


@dataclass(frozen=True, slots=True)
class ModuleRequest:
    """One ``import`` or ``export ... from`` of a module: the specifier and
    the import attributes (``with { type: "json" }``).
    """

    specifier: str
    attributes: Mapping[str, str] = field(default_factory=dict)


class Script(Protocol):
    """The referrer of an ``import()`` that is not in module code, as the load
    hook gets it: a script (from ``evaluate_script``, or the script that called
    ``eval``) or, with a ``url`` of ``None``, a realm with no script or module
    running (an ``import()`` in a job that the host queued). Handles
    of one script are equal and hash alike.
    """

    @property
    def url(self) -> str | None:
        """What ``evaluate_script`` was given, to resolve the specifier
        against.
        """
        ...

    @property
    def realm(self) -> Realm:
        """The realm to make the module in."""
        ...


class Module(Protocol):
    """A module of a realm. Handles of one module are one object."""

    @property
    def url(self) -> str | None:
        """What the host named it."""
        ...

    @property
    def requests(self) -> tuple[ModuleRequest, ...]:
        """What it imports, in source order, without repeats. Empty for a
        synthetic or JSON module.
        """
        ...

    @property
    def status(self) -> str:
        """``"new"`` (imports not loaded), ``"unlinked"``, ``"linking"``,
        ``"linked"``, ``"evaluating"``, ``"evaluating-async"`` or
        ``"evaluated"``. A synthetic or JSON module starts ``"unlinked"``.
        """
        ...

    @property
    def error(self) -> ThrownError | None:
        """Why evaluation failed, once it has."""
        ...

    @property
    def load_error(self) -> ThrownError | None:
        """Why the last :meth:`load` failed, if it did."""
        ...

    def load(self, host_value: Any = None) -> Object:
        """``LoadRequestedModules``: load the graph through the host's hook,
        which gets ``host_value``. Gives a promise, settled when all of it is
        loaded, which may be before this returns. A module without requests
        is loaded at once.
        """
        ...

    def link(self) -> None:
        """``Link``; a ``ThrownError`` (a ``SyntaxError``) for a missing or
        ambiguous export.
        """
        ...

    def evaluate(
        self, progress: Callable[[ProgressEvent], object] | None = None
    ) -> Object:
        """``Evaluate``: run the module and what it imports, and give the
        promise of that. A script error rejects the promise and is
        :attr:`error`; it is not raised. ``Terminated`` is raised.
        ``progress`` is as for ``evaluate_script``.
        """
        ...

    @property
    def namespace(self) -> Object:
        """The module namespace object; the module must be linked."""
        ...

    def set_export(self, name: str, value: Any) -> None:
        """Set an export of a synthetic module, at any time. ``KeyError`` for
        a name it was not made with, ``TypeError`` for another module.
        """
        ...

    def is_graph_async(self) -> bool:
        """``IsGraphAsync``: whether this module, or any module it imports,
        directly or not, has top-level ``await``. A synthetic or JSON module
        has none. It only reads, and ``import()`` is not part of the graph.
        ``ValueError`` before :meth:`link` has succeeded.
        """
        ...
