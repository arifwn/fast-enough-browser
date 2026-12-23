"""Mutation observers (DOM Standard §4.3).

``nodes`` calls the queueing functions only while ``_OBSERVING`` is not empty,
so a mutation costs one test when no observer exists anywhere (ADR 0031).
"""

from __future__ import annotations

import itertools
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._agent import MicrotaskHook, agent, report_exception

if TYPE_CHECKING:
    from .nodes import Node

# ids of the observers that may be registered somewhere. Imported by name in
# ``nodes``, so it is changed in place and never rebound.
_OBSERVING: set[int] = set()
_creation_index = itertools.count()


@dataclass(frozen=True, slots=True, eq=False)
class MutationRecord:
    """One change. ``added_nodes`` and ``removed_nodes`` are tuples."""

    type: str
    target: Node
    added_nodes: tuple[Node, ...] = ()
    removed_nodes: tuple[Node, ...] = ()
    previous_sibling: Node | None = None
    next_sibling: Node | None = None
    attribute_name: str | None = None
    attribute_namespace: str | None = None
    old_value: str | None = None


class _Options:
    __slots__ = (
        "attribute_filter",
        "attribute_old_value",
        "attributes",
        "character_data",
        "character_data_old_value",
        "child_list",
        "subtree",
    )


class _Registration:
    """An entry of a node's registered observer list.

    ``source`` is ``None``, or for a transient registration the registration
    it was made from. The node owns it; the observer only refers weakly, so an
    observer never keeps a node alive.
    """

    __slots__ = ("__weakref__", "node", "observer", "options", "source")

    def __init__(
        self,
        node: Node,
        observer: MutationObserver,
        options: _Options,
        source: _Registration | None,
    ) -> None:
        self.node = node
        self.observer = observer
        self.options = options
        self.source = source

    def detach(self) -> None:
        registrations = self.node._registrations
        key = (self.observer, self.source)
        if registrations.get(key) is self:
            del registrations[key]


class MutationObserver:
    """Collects records of changes and hands them to ``callback``.

    ``callback(records, observer)`` runs at a microtask checkpoint: see
    ``Document.notify_mutation_observers`` and
    ``set_mutation_microtask_hook``.
    """

    def __init__(
        self,
        callback: Callable[[list[MutationRecord], MutationObserver], object],
    ) -> None:
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._callback = callback
        self._index = next(_creation_index)
        self._records: list[MutationRecord] = []
        self._registrations: weakref.WeakSet[_Registration] = weakref.WeakSet()
        self._transients: weakref.WeakSet[_Registration] = weakref.WeakSet()
        weakref.finalize(self, _OBSERVING.discard, id(self))

    def observe(
        self,
        target: Node,
        *,
        child_list: bool = False,
        attributes: bool | None = None,
        character_data: bool | None = None,
        subtree: bool = False,
        attribute_old_value: bool | None = None,
        character_data_old_value: bool | None = None,
        attribute_filter: Iterable[str] | None = None,
    ) -> None:
        """Watch ``target``, replacing any options given for it before.

        The keywords are those of ``MutationObserverInit``; ``None`` means
        omitted. Raises ``TypeError`` for the combinations the DOM rejects.
        """
        from .nodes import Node

        if not isinstance(target, Node):
            raise TypeError("target must be a Node")
        if isinstance(attribute_filter, str):
            raise TypeError("attribute_filter must be a sequence of names")
        if attributes is None and (
            attribute_old_value is not None or attribute_filter is not None
        ):
            attributes = True
        if character_data is None and character_data_old_value is not None:
            character_data = True
        if not (child_list or attributes or character_data):
            raise TypeError("one of child_list, attributes, character_data is needed")
        if attribute_old_value and not attributes:
            raise TypeError("attribute_old_value needs attributes")
        if attribute_filter is not None and not attributes:
            raise TypeError("attribute_filter needs attributes")
        if character_data_old_value and not character_data:
            raise TypeError("character_data_old_value needs character_data")

        options = _Options()
        options.child_list = bool(child_list)
        options.attributes = bool(attributes)
        options.character_data = bool(character_data)
        options.subtree = bool(subtree)
        options.attribute_old_value = bool(attribute_old_value)
        options.character_data_old_value = bool(character_data_old_value)
        options.attribute_filter = (
            None
            if attribute_filter is None
            else frozenset(str(name) for name in attribute_filter)
        )

        registrations = _registrations_of(target)
        if registrations is None:
            registrations = target._registrations = {}
        registered = registrations.get((self, None))
        if registered is not None:
            for transient in list(self._transients):
                if transient.source is registered:
                    transient.detach()
                    self._transients.discard(transient)
            registered.options = options
        else:
            registered = _Registration(target, self, options, None)
            registrations[(self, None)] = registered
            self._registrations.add(registered)
        _OBSERVING.add(id(self))

    def disconnect(self) -> None:
        """Stop observing and drop the undelivered records."""
        for registration in list(self._registrations):
            registration.detach()
        self._registrations.clear()
        self._remove_transients()
        self._records = []
        agent.pending.pop(self, None)
        _OBSERVING.discard(id(self))

    def take_records(self) -> list[MutationRecord]:
        """Return and forget the undelivered records."""
        records, self._records = self._records, []
        return records

    def _remove_transients(self) -> None:
        if self._transients:
            for transient in list(self._transients):
                transient.detach()
            self._transients.clear()


def _registrations_of(node: Node) -> dict | None:
    """The node's registered observer list, or ``None``.

    Reading an unset slot raises inside the interpreter, which is ten times
    the cost of reading ``None``, so the first read fills it in.
    """
    try:
        return node._registrations
    except AttributeError:
        node._registrations = None
        return None


def queue_record(
    type: str,
    target: Node,
    added: tuple[Node, ...] = (),
    removed: tuple[Node, ...] = (),
    previous: Node | None = None,
    next: Node | None = None,
    name: str | None = None,
    namespace: str | None = None,
    old_value: str | None = None,
) -> None:
    """The DOM's "queue a mutation record"."""
    interested: dict[MutationObserver, str | None] = {}
    node: Node | None = target
    while node is not None:
        registrations = _registrations_of(node)
        if registrations:
            for registration in registrations.values():
                options = registration.options
                if node is not target and not options.subtree:
                    continue
                if type == "childList":
                    if not options.child_list:
                        continue
                    wants_old = False
                elif type == "attributes":
                    if not options.attributes:
                        continue
                    names = options.attribute_filter
                    if names is not None and (
                        name not in names or namespace is not None
                    ):
                        continue
                    wants_old = options.attribute_old_value
                else:
                    if not options.character_data:
                        continue
                    wants_old = options.character_data_old_value
                observer = registration.observer
                if wants_old:
                    interested[observer] = old_value
                elif observer not in interested:
                    interested[observer] = None
        node = node.parent
    if not interested:
        return
    for observer, old in interested.items():
        observer._records.append(
            MutationRecord(
                type,
                target,
                added,
                removed,
                previous,
                next,
                name,
                namespace,
                old,
            )
        )
        agent.pending[observer] = None
    _queue_microtask()


def add_transient_observers(nodes: Iterable[Node], parent: Node) -> None:
    """Keep watching ``nodes``, removed from ``parent``, until delivery."""
    sources: list[_Registration] = []
    ancestor: Node | None = parent
    while ancestor is not None:
        registrations = _registrations_of(ancestor)
        if registrations:
            sources.extend(
                registration.source or registration
                for registration in registrations.values()
                if registration.options.subtree
            )
        ancestor = ancestor.parent
    if not sources:
        return
    for node in nodes:
        registrations = _registrations_of(node)
        if registrations is None:
            registrations = node._registrations = {}
        for source in sources:
            observer = source.observer
            key = (observer, source)
            if key in registrations:
                continue
            transient = _Registration(node, observer, source.options, source)
            registrations[key] = transient
            observer._transients.add(transient)
            agent.pending[observer] = None
    _queue_microtask()


def _queue_microtask() -> None:
    hook = agent.microtask_hook
    if hook is None or agent.microtask_queued or not agent.pending:
        return
    agent.microtask_queued = True
    hook(notify_mutation_observers)


def set_mutation_microtask_hook(hook: MicrotaskHook | None) -> MicrotaskHook | None:
    """Set this thread's way to "queue a mutation observer microtask".

    When a mutation first needs delivery, ``hook(notify)`` is called; the host
    must schedule ``notify()`` for its next microtask checkpoint and must not
    call it from inside ``hook`` (the tree is still being changed). A hook set
    while records are already waiting is called at once. ``None`` removes the
    hook, leaving delivery to ``Document.notify_mutation_observers()``.
    Returns the previous hook.
    """
    previous = agent.microtask_hook
    agent.microtask_hook = hook
    agent.microtask_queued = False
    _queue_microtask()
    return previous


def notify_mutation_observers() -> None:
    """The DOM's "notify mutation observers", once. Nested calls do nothing."""
    if agent.notifying:
        return
    agent.notifying = True
    try:
        agent.microtask_queued = False
        observers = sorted(agent.pending, key=lambda observer: observer._index)
        agent.pending = {}
        for observer in observers:
            records = observer.take_records()
            observer._remove_transients()
            if records:
                try:
                    observer._callback(records, observer)
                except Exception as error:  # noqa: BLE001
                    report_exception(error, observer._callback)
    finally:
        agent.notifying = False


def run_checkpoint() -> None:
    """Notify until nothing is pending, as a microtask checkpoint would."""
    while agent.pending and not agent.notifying:
        notify_mutation_observers()
