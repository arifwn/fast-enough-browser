from __future__ import annotations

from collections.abc import Sequence

__version__ = "0.10.1"

__all__ = ["__version__", "execute_from_command_line"]


def execute_from_command_line(argv: Sequence[str] | None = None) -> int:
    """Run the browser (the `fastenough` and `fbrowse` scripts and `python -m fastenough`)."""
    from fastenough.browser import main  # lazy: keep `import fastenough` light

    return main(list(argv) if argv is not None else None)
