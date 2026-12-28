"""The host hooks of ECMA-262 (ADR 0040, "Host hooks").

An engine calls the hooks it implements; the reference engine calls
``make_job_callback(callback)`` (returning any host-defined value),
``call_job_callback(host_defined, callback, this, *args)`` (which must call
``callback`` and return its result),
``promise_rejection_tracker(promise, operation)`` (``"reject"`` or
``"handle"``), and the module hooks below. ``None`` means the
specification's default.

The module hooks are called so (``js.api.modules``):

``load_imported_module(referrer, specifier, attributes, host_value, finish)``
    ``referrer`` is the importing :class:`~.modules.Module`, or, for an
    ``import()`` outside module code, a :class:`~.modules.Script` (the script
    or ``eval`` caller, or the realm, with a ``url`` of ``None``). A host
    resolves a relative ``specifier`` against ``referrer.url``. ``specifier``
    is a ``str``, ``attributes`` a ``dict`` of ``str`` and ``host_value`` what
    ``load`` was given (``None`` for ``import()``). An ``import()`` calls the
    hook every time, and what it raises or fails with rejects its promise. Return the :class:`~.modules.Module` to use (of the
    same agent), or ``None`` and call ``finish(result)`` later, on the
    agent's thread, with the module or with an exception (``ThrowError``,
    ``ThrownError``) that the load fails with. Raising works as returning a
    failure: what a host function may raise is what the script gets, any
    other exception goes to the error reporter and the load fails with a
    plain ``Error``. The same ``(referrer, specifier, attributes)`` must give
    the same module, so keep a map; only the first ``finish`` counts. A
    module imported with ``type: "json"`` must be one from
    ``create_json_module``.

``get_supported_import_attributes() -> Iterable[str]``
    The keys of ``with`` the host takes, such as ``["type"]``. The default is
    none, so that any attribute is a ``SyntaxError``.

``get_import_meta_properties(module) -> Mapping[str, value]``
    The properties of the module's ``import.meta``, when first read.

``finalize_import_meta(meta, module)``
    Called after that with the ``js.Object`` itself.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

__all__ = ["HostHooks"]

Hook = Callable[..., Any] | None


@dataclass(frozen=True, slots=True)
class HostHooks:
    """The host-defined operations an embedder may supply, named as the
    specification's, without ``Host``, in snake case.
    """

    make_job_callback: Hook = None
    call_job_callback: Hook = None
    enqueue_generic_job: Hook = None
    enqueue_timeout_job: Hook = None
    enqueue_finalization_registry_cleanup_job: Hook = None
    promise_rejection_tracker: Hook = None
    load_imported_module: Hook = None
    get_import_meta_properties: Hook = None
    finalize_import_meta: Hook = None
    get_supported_import_attributes: Hook = None
    ensure_can_compile_strings: Hook = None
    get_code_for_eval: Hook = None
    ensure_can_add_private_element: Hook = None
    resize_array_buffer: Hook = None
    grow_shared_array_buffer: Hook = None
    has_source_text_available: Hook = None
