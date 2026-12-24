"""Unit tests for the ``fastenough.sandbox`` public API."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from fastenough import sandbox


def _clean_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in ("PATH", "LANG", "LC_ALL")
    }


def _run_child(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=_clean_env(),
        close_fds=True,
        check=False,
    )


def test_lock_validates_keep_fds() -> None:
    with pytest.raises(ValueError, match="keep_fds"):
        sandbox.lock(keep_fds=(-1,))

    with pytest.raises(ValueError, match="keep_fds"):
        sandbox.lock(keep_fds=(True,))


@pytest.mark.parametrize("bad_limit", [0, -1024])
def test_lock_rejects_non_positive_memory_limit(bad_limit: int) -> None:
    with pytest.raises(ValueError, match="memory_limit"):
        sandbox.lock(memory_limit=bad_limit)


@pytest.mark.parametrize("bad_limit", [True, "100", 1.5])
def test_lock_rejects_non_int_memory_limit(bad_limit: object) -> None:
    with pytest.raises(TypeError, match="memory_limit"):
        sandbox.lock(memory_limit=bad_limit)  # type: ignore[arg-type]


def test_lock_non_linux_applies_limits_and_reports_insufficient() -> None:
    code = (
        "import json, sys\n"
        "from fastenough import sandbox\n"
        "sys.platform = 'darwin'\n"
        "report = sandbox.lock(keep_fds=(0, 1, 2), memory_limit=256 * 1024 * 1024)\n"
        "print(json.dumps({\n"
        "    'platform': report.platform,\n"
        "    'sufficient': report.sufficient,\n"
        "    'limits': dict(report.limits),\n"
        "    'not_applied': dict(report.not_applied),\n"
        "}))\n"
    )
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["platform"] == "darwin"
    assert data["sufficient"] is False
    assert "sandbox" in data["not_applied"]
    assert "RLIMIT_AS" in data["limits"]


def test_prepare_engine_warms_fonts_and_sheet() -> None:
    code = (
        "import json, sys\n"
        "from fastenough import sandbox\n"
        "assert 'fastenough.dom' not in sys.modules\n"
        "sandbox.prepare_engine()\n"
        "from fastenough.renderer.fonts.bitmap import _BUNDLED_SIZES, _FONT_CACHE\n"
        "print(json.dumps({\n"
        "    'dom_loaded': 'fastenough.dom' in sys.modules,\n"
        "    'css_loaded': 'fastenough.css' in sys.modules,\n"
        "    'renderer_loaded': 'fastenough.renderer' in sys.modules,\n"
        "    'cached_fonts': sorted(_FONT_CACHE),\n"
        "    'bundled_fonts': sorted(_BUNDLED_SIZES),\n"
        "}))\n"
    )
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["dom_loaded"] is True
    assert data["css_loaded"] is True
    assert data["renderer_loaded"] is True
    assert data["cached_fonts"] == data["bundled_fonts"]
