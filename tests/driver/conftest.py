"""The local servers of the ``net`` tests, for navigation tests."""

import importlib.util
from pathlib import Path

_SOURCE = Path(__file__).parents[1] / "net" / "conftest.py"
_spec = importlib.util.spec_from_file_location("driver_net_servers", _SOURCE)
assert _spec is not None
assert _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

server = _module.server
