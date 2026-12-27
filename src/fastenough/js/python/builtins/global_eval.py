"""``eval`` (``sec-eval-x``), and the realm state evaluation needs."""

from __future__ import annotations

from typing import Any

from fastenough.js.python.runtime.environments import GlobalEnvironment
from fastenough.js.python.runtime.symbols import ITERATOR


def install(realm: Any) -> None:
    """Installed last: also the global environment and the intrinsics only
    evaluation uses.
    """
    intrinsics = realm.intrinsics
    global_object = realm.global_object
    intrinsics["%GlobalEnv%"] = GlobalEnvironment(global_object, global_object)
    values = intrinsics["%Array.prototype%"].properties[ITERATOR].value
    intrinsics["%Array.prototype.values%"] = values
