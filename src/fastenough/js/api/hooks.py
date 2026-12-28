"""The host hooks of ECMA-262 (ADR 0040, "Host hooks").

An engine calls the hooks it implements; the reference engine calls
``make_job_callback(callback)`` (returning any host-defined value),
``call_job_callback(host_defined, callback, this, *args)`` (which must call
``callback`` and return its result) and
``promise_rejection_tracker(promise, operation)`` (``"reject"`` or
``"handle"``). ``None`` means the specification's default.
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
