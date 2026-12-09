"""Platform shells. Import them through ``fastenough.ui.load_shell``."""

from __future__ import annotations

import sys


def not_implemented(name: str) -> int:
    """Placeholder ``run`` result for shells that do not exist yet."""
    print(f"The {name} shell is not implemented yet. Coming soon...", file=sys.stderr)
    return 1
