"""``dns`` and connecting by host name, compared with Node 26.15.0's output
(``data/dns.json``). Only ``localhost``, addresses and names under
``.invalid``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from fastenough.js.node.runtime import Runtime

DATA = Path(__file__).parent / "data"
EXPECTED = json.loads((DATA / "dns.json").read_text(encoding="utf-8"))

# Each program loads the streams first, about a second.
pytestmark = pytest.mark.slow


def _run(source: str) -> str:
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(stdout=out, stderr=err, env={})
    runtime.run_script(source, url="[eval]")
    status = runtime.run_loop()
    assert (status, err.getvalue()) == (0, "")
    return out.getvalue()


@pytest.mark.parametrize("name", EXPECTED)
def test_dns(name: str) -> None:
    source = (DATA / "dns" / f"{name}.js").read_text(encoding="utf-8")
    assert _run(source) == EXPECTED[name]


@pytest.mark.parametrize("name", ["resolve4", "reverse", "setServers"])
def test_dns_client_functions_are_refused(name: str) -> None:
    source = f"""
    for (const dns of [require('dns'), require('dns/promises')]) {{
      try {{ dns.{name}('localhost', () => {{}}); }}
      catch (error) {{ console.log(error.code, error.message); }}
    }}
    """
    assert _run(source) == "".join(
        f"ERR_NOT_SUPPORTED_YET {module}.{name} is not supported yet by fastenough.js\n"
        for module in ("dns", "dns.promises")
    )
