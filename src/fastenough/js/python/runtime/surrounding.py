"""The surrounding agent and the current realm (``sec-agents``).

``Agent.run`` sets the agent for the thread it runs on and restores the one
before. Abstract operations read it only where the specification says "the
current Realm Record": to make an object or to throw.
"""

from __future__ import annotations

import threading
from typing import Any

__all__ = ["current_agent", "current_realm", "local"]


class _Local(threading.local):
    agent: Any = None


local = _Local()


def current_agent() -> Any:
    """The agent running on this thread. ``RuntimeError`` outside a run."""
    agent = local.agent
    if agent is None:
        raise RuntimeError("no agent is running on this thread")
    return agent


def current_realm() -> Any:
    """The realm of the running execution context (``sec-current-realm``)."""
    return current_agent().contexts[-1].realm
