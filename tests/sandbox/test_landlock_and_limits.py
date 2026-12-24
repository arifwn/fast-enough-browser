"""Tests for Landlock, ``PR_SET_NO_NEW_PRIVS``, fd cleanup, and resource limits."""

from __future__ import annotations

import json
import os
import resource
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from fastenough.sandbox._linux import landlock_ruleset_spec


def _clean_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in ("PATH", "LANG", "LC_ALL")
    }


def _run_child(
    code: str, *, pass_fds: tuple[int, ...] = ()
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=_clean_env(),
        close_fds=True,
        pass_fds=pass_fds,
        check=False,
    )


@pytest.mark.parametrize(
    ("abi", "expected_size", "expected_present", "expected_missing"),
    [
        pytest.param(
            1,
            8,
            {"execute", "read_file", "write_file", "read_dir"},
            {"refer", "truncate", "bind_tcp", "connect_tcp", "signal"},
            id="abi-1",
        ),
        pytest.param(
            2,
            8,
            {"refer"},
            {"truncate", "bind_tcp", "signal"},
            id="abi-2",
        ),
        pytest.param(
            3,
            8,
            {"refer", "truncate"},
            {"bind_tcp", "ioctl_dev", "signal"},
            id="abi-3",
        ),
        pytest.param(
            4,
            16,
            {"bind_tcp", "connect_tcp"},
            {"ioctl_dev", "abstract_unix_socket", "signal"},
            id="abi-4",
        ),
        pytest.param(
            5,
            16,
            {"ioctl_dev"},
            {"abstract_unix_socket", "signal", "resolve_unix"},
            id="abi-5",
        ),
        pytest.param(
            6,
            24,
            {"abstract_unix_socket", "signal"},
            {"resolve_unix", "bind_udp", "connect_send_udp"},
            id="abi-6",
        ),
        pytest.param(
            9,
            24,
            {"resolve_unix"},
            {"bind_udp", "connect_send_udp"},
            id="abi-9",
        ),
        pytest.param(
            10,
            24,
            {"resolve_unix", "bind_udp", "connect_send_udp", "signal"},
            set(),
            id="abi-10",
        ),
    ],
)
def test_landlock_ruleset_spec_tracks_abi(
    abi: int,
    expected_size: int,
    expected_present: set[str],
    expected_missing: set[str],
) -> None:
    spec = landlock_ruleset_spec(abi)

    assert len(spec.attr_bytes) == expected_size
    assert expected_present <= set(spec.handled)
    assert expected_missing <= set(spec.missing)
    assert set(spec.handled).isdisjoint(set(spec.missing))


def test_lock_applies_landlock_no_new_privs_and_limits(tmp_path: Path) -> None:
    existing = tmp_path / "existing.txt"
    existing.write_text("hello", encoding="utf-8")

    code = (
        "import json\n"
        "from fastenough import sandbox\n"
        "report = sandbox.lock(memory_limit=512 * 1024 * 1024)\n"
        "print(json.dumps({\n"
        "    'platform': report.platform,\n"
        "    'sufficient': report.sufficient,\n"
        "    'no_new_privs': report.no_new_privs,\n"
        "    'landlock_abi': report.landlock_abi,\n"
        "    'landlock_handled': list(report.landlock_handled),\n"
        "    'landlock_missing': list(report.landlock_missing),\n"
        "    'seccomp': report.seccomp,\n"
        "    'seccomp_arch': report.seccomp_arch,\n"
        "    'limits': dict(report.limits),\n"
        "    'not_applied': dict(report.not_applied),\n"
        "}))\n"
    )
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["platform"] == "linux"
    assert data["sufficient"] is True
    assert data["no_new_privs"] is True
    assert isinstance(data["landlock_abi"], int)
    assert data["landlock_abi"] >= 1
    assert "read_file" in data["landlock_handled"]
    assert data["seccomp"] is True
    assert data["not_applied"] == {}
    assert data["limits"]["RLIMIT_CORE"] == [0, 0]
    assert data["limits"]["RLIMIT_FSIZE"] == [0, 0]
    assert data["limits"]["RLIMIT_NPROC"] == [0, 0]
    assert data["limits"]["RLIMIT_AS"][0] <= 512 * 1024 * 1024


def test_landlock_denies_filesystem_and_exec(tmp_path: Path) -> None:
    existing = tmp_path / "existing.txt"
    existing.write_text("secret", encoding="utf-8")
    target = tmp_path / "new.txt"
    subdir = tmp_path / "subdir"

    code = (
        "import json, os\n"
        "from fastenough import sandbox\n"
        "report = sandbox.lock()\n"
        "assert report.landlock_abi is not None\n"
        "results = {}\n"
        "def check(name, fn):\n"
        "    try:\n"
        "        fn()\n"
        "        results[name] = 'ALLOWED'\n"
        "    except OSError as exc:\n"
        "        results[name] = exc.errno\n"
        f"check('open_read', lambda: open({str(existing)!r}, 'r'))\n"
        f"check('open_write', lambda: open({str(target)!r}, 'w'))\n"
        f"check('listdir', lambda: os.listdir({str(tmp_path)!r}))\n"
        f"check('remove', lambda: os.remove({str(existing)!r}))\n"
        f"check('rename', lambda: os.rename({str(existing)!r}, {str(target)!r}))\n"
        f"check('mkdir', lambda: os.mkdir({str(subdir)!r}))\n"
        "check('execv', lambda: os.execv('/bin/true', ['/bin/true']))\n"
        "print(json.dumps(results))\n"
    )
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    results = json.loads(proc.stdout)
    for name, err_no in results.items():
        assert isinstance(err_no, int), f"{name} unexpectedly succeeded: {err_no}"
        assert err_no != 0, f"{name} returned errno 0"


def test_landlock_denies_tcp_and_scopes_ipc() -> None:
    srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    abs_name = f"\x00fastenough-landlock-test-{os.getpid()}"
    srv_sock.bind(abs_name)
    srv_sock.listen(1)

    try:
        code = (
            "import json, os, socket\n"
            "from fastenough.sandbox import _linux\n"
            "nnp, nnp_err = _linux.enable_no_new_privs()\n"
            "assert nnp, nnp_err\n"
            "abi, _, _, ll_err = _linux.apply_landlock()\n"
            "assert abi is not None, ll_err\n"
            "out = {'abi': abi}\n"
            "def check(name, fn):\n"
            "    try:\n"
            "        fn()\n"
            "        out[name] = 'ALLOWED'\n"
            "    except OSError as exc:\n"
            "        out[name] = exc.errno\n"
            "if abi >= 4:\n"
            "    s1 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    check('tcp_bind', lambda: s1.bind(('127.0.0.1', 0)))\n"
            "    s1.close()\n"
            "    s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
            "    check('tcp_connect', lambda: s2.connect(('127.0.0.1', 1)))\n"
            "    s2.close()\n"
            "if abi >= 6:\n"
            "    check('kill_parent', lambda: os.kill(os.getppid(), 0))\n"
            "    s3 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
            f"    check('unix_abs', lambda: s3.connect({abs_name!r}))\n"
            "    s3.close()\n"
            "print(json.dumps(out))\n"
        )
        proc = _run_child(code)
    finally:
        srv_sock.close()

    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    if out["abi"] >= 4:
        assert isinstance(out["tcp_bind"], int)
        assert isinstance(out["tcp_connect"], int)
    if out["abi"] >= 6:
        assert isinstance(out["kill_parent"], int)
        assert isinstance(out["unix_abs"], int)


def test_lock_closes_unkept_fds_and_keeps_passed_pipe(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("hidden", encoding="utf-8")
    r_fd, w_fd = os.pipe()
    try:
        os.set_inheritable(w_fd, True)
        code = (
            "import errno, json, os\n"
            "from fastenough import sandbox\n"
            f"unkept = os.open({str(secret)!r}, os.O_RDONLY)\n"
            f"report = sandbox.lock(keep_fds=({w_fd},))\n"
            f"os.write({w_fd}, b'ok')\n"
            "try:\n"
            "    os.fstat(unkept)\n"
            "    closed = False\n"
            "except OSError as exc:\n"
            "    closed = (exc.errno == errno.EBADF)\n"
            "print(json.dumps({'closed': closed, 'abi': report.landlock_abi}))\n"
        )
        proc = _run_child(code, pass_fds=(w_fd,))
    finally:
        os.close(w_fd)
        pipe_bytes = os.read(r_fd, 64)
        os.close(r_fd)

    assert proc.returncode == 0, proc.stderr
    assert pipe_bytes == b"ok"
    assert json.loads(proc.stdout)["closed"] is True


def test_missing_landlock_is_reported_not_fatal() -> None:
    code = (
        "import json\n"
        "from fastenough import sandbox\n"
        "from fastenough.sandbox import _linux\n"
        "_linux._landlock_abi = lambda _libc: (None, 'Landlock syscall not supported by kernel (ENOSYS)')\n"
        "report = sandbox.lock()\n"
        "print(json.dumps({\n"
        "    'sufficient': report.sufficient,\n"
        "    'no_new_privs': report.no_new_privs,\n"
        "    'landlock_abi': report.landlock_abi,\n"
        "    'landlock_missing': list(report.landlock_missing),\n"
        "    'not_applied': dict(report.not_applied),\n"
        "}))\n"
    )
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["sufficient"] is False
    assert data["no_new_privs"] is True
    assert data["landlock_abi"] is None
    assert "landlock" in data["landlock_missing"]
    assert "ENOSYS" in data["not_applied"]["landlock"]


def test_memory_limit_caps_at_existing_soft_limit() -> None:
    soft, _ = resource.getrlimit(resource.RLIMIT_AS)
    code = (
        "import json, resource\n"
        "from fastenough import sandbox\n"
        "resource.setrlimit(resource.RLIMIT_AS, (128 * 1024 * 1024, 128 * 1024 * 1024))\n"
        "report = sandbox.lock(memory_limit=512 * 1024 * 1024)\n"
        "print(json.dumps(dict(report.limits)))\n"
    )
    if soft != resource.RLIM_INFINITY and soft < 128 * 1024 * 1024:
        pytest.skip("parent RLIMIT_AS is already lower than 128 MiB")
    proc = _run_child(code)

    assert proc.returncode == 0, proc.stderr
    limits = json.loads(proc.stdout)
    assert limits["RLIMIT_AS"] == [128 * 1024 * 1024, 128 * 1024 * 1024]
