"""``internalBinding('os')``: operating system information and constants."""

from __future__ import annotations

import errno as errno_mod
import os
import platform as platform_mod
import signal as signal_mod
import socket
import sys
import time
from typing import TYPE_CHECKING, Any

import fastenough.js.api as js

from .host import NODE_PLATFORM

if TYPE_CHECKING:
    from fastenough.js.node.runtime import Runtime

try:
    import pwd
except ImportError:  # Windows
    pwd = None  # type: ignore[assignment]

__all__ = ["create"]

_ARCH_MAP = {
    "x86_64": "x64",
    "amd64": "x64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "i386": "ia32",
    "i686": "ia32",
    "x86": "ia32",
    "armv7l": "arm",
    "armv8l": "arm",
    "ppc64le": "ppc64",
    "ppc64": "ppc64",
    "s390x": "s390x",
    "riscv64": "riscv64",
}

_EXCLUDED_SIGNALS = {
    "SIG_DFL",
    "SIG_IGN",
    "SIG_BLOCK",
    "SIG_UNBLOCK",
    "SIG_SETMASK",
}


def _uname_field(index: int, fallback: str) -> str:
    if hasattr(os, "uname"):
        return os.uname()[index]
    return fallback


def _get_arch() -> str:
    mach = _uname_field(4, platform_mod.machine()).lower()
    return _ARCH_MAP.get(mach, mach)


def _get_type() -> str:
    if NODE_PLATFORM == "win32":
        return "Windows_NT"
    return _uname_field(0, platform_mod.system())


def _get_release() -> str:
    return _uname_field(2, platform_mod.release())


def _get_version() -> str:
    return _uname_field(3, platform_mod.version())


def _get_machine() -> str:
    return _uname_field(4, platform_mod.machine())


def _get_homedir(runtime: Runtime) -> str:
    if NODE_PLATFORM == "win32":
        home = runtime.env.get("USERPROFILE")
        if home is not None:
            return home
        drive = runtime.env.get("HOMEDRIVE", "")
        path = runtime.env.get("HOMEPATH", "")
        if drive or path:
            return f"{drive}{path}"
    else:
        if "HOME" in runtime.env:
            return runtime.env["HOME"]
        if pwd is not None:
            try:
                return pwd.getpwuid(os.getuid()).pw_dir
            except KeyError:
                pass
    return ""


def _get_tmpdir(runtime: Runtime) -> str:
    if NODE_PLATFORM == "win32":
        path = (
            runtime.env.get("TEMP")
            or runtime.env.get("TMP")
            or (
                f"{runtime.env.get('SystemRoot', '')}\\temp"
                if runtime.env.get("SystemRoot")
                else ""
            )
            or (
                f"{runtime.env.get('windir', '')}\\temp"
                if runtime.env.get("windir")
                else ""
            )
        )
        if (
            len(path) > 1
            and path.endswith(("\\", "/"))
            and not (len(path) == 3 and path[1] == ":")
        ):
            path = path[:-1]
        return path
    path = (
        runtime.env.get("TMPDIR")
        or runtime.env.get("TMP")
        or runtime.env.get("TEMP")
        or "/tmp"
    )
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"
    return path


def _read_proc_cpus() -> list[dict[str, Any]]:
    count = os.cpu_count() or 1
    models: list[str] = []
    speeds: list[float] = []
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            model = ""
            speed = 0.0
            for line in f:
                if not line.strip():
                    if model or speed:
                        models.append(model or "unknown")
                        speeds.append(speed)
                        model = ""
                        speed = 0.0
                    continue
                if ":" not in line:
                    continue
                key, _, val = line.partition(":")
                key = key.strip()
                val = val.strip()
                if key == "model name":
                    model = val
                elif key == "cpu MHz":
                    try:
                        speeds_val = float(val)
                        speed = round(speeds_val)
                    except ValueError:
                        pass
            if model or speed:
                models.append(model or "unknown")
                speeds.append(speed)
    except OSError:
        pass

    times_list: list[dict[str, float]] = []
    try:
        clk_tck = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        ms_per_tick = 1000.0 / clk_tck
        with open("/proc/stat", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("cpu") and len(line) > 3 and line[3].isdigit():
                    parts = line.split()
                    vals = [int(x) for x in parts[1:]]
                    user = (vals[0] if len(vals) > 0 else 0) * ms_per_tick
                    nice = (vals[1] if len(vals) > 1 else 0) * ms_per_tick
                    sys_t = (vals[2] if len(vals) > 2 else 0) * ms_per_tick
                    idle = (vals[3] if len(vals) > 3 else 0) * ms_per_tick
                    irq = (vals[5] if len(vals) > 5 else 0) * ms_per_tick
                    times_list.append(
                        {
                            "user": float(int(user)),
                            "nice": float(int(nice)),
                            "sys": float(int(sys_t)),
                            "idle": float(int(idle)),
                            "irq": float(int(irq)),
                        }
                    )
    except (OSError, ValueError):
        pass

    fallback_model = _get_machine() or "unknown"
    out: list[dict[str, Any]] = []
    for idx in range(count):
        out.append(
            {
                "model": models[idx] if idx < len(models) else fallback_model,
                "speed": float(speeds[idx]) if idx < len(speeds) else 0.0,
                "times": (
                    times_list[idx]
                    if idx < len(times_list)
                    else {
                        "user": 0.0,
                        "nice": 0.0,
                        "sys": 0.0,
                        "idle": 0.0,
                        "irq": 0.0,
                    }
                ),
            }
        )
    return out


def _mem_info() -> tuple[float, float]:
    total = 0.0
    free = 0.0
    try:
        mem: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                key, _, rest = line.partition(":")
                parts = rest.split()
                if parts:
                    try:
                        mem[key] = int(parts[0]) * 1024
                    except ValueError:
                        pass
        if "MemTotal" in mem:
            total = float(mem["MemTotal"])
        if "MemFree" in mem:
            free = float(mem["MemFree"])
        elif "MemAvailable" in mem:
            free = float(mem["MemAvailable"])
        if total > 0:
            return total, free
    except OSError:
        pass

    if hasattr(os, "sysconf"):
        try:
            page = os.sysconf("SC_PAGE_SIZE")
            pages = os.sysconf("SC_PHYS_PAGES")
            avail = os.sysconf("SC_AVPHYS_PAGES")
            return float(page * pages), float(page * avail)
        except (OSError, ValueError):
            pass
    return 0.0, 0.0


def _get_uptime() -> float:
    try:
        with open("/proc/uptime", encoding="utf-8", errors="replace") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return float(time.monotonic())


def _get_constants() -> dict[str, Any]:
    errno_dict: dict[str, int] = {}
    for name in dir(errno_mod):
        if name.startswith("E") and name.isupper():
            val = getattr(errno_mod, name)
            if isinstance(val, int):
                errno_dict[name] = val

    sig_dict: dict[str, int] = {}
    for name in dir(signal_mod):
        if name.startswith("SIG") and name not in _EXCLUDED_SIGNALS:
            val = getattr(signal_mod, name)
            if isinstance(val, int):
                sig_dict[name] = int(val)

    return {
        "UV_UDP_REUSEADDR": 4,
        "dlopen": {},
        "errno": errno_dict,
        "signals": sig_dict,
        "priority": {
            "PRIORITY_LOW": 19,
            "PRIORITY_BELOW_NORMAL": 10,
            "PRIORITY_NORMAL": 0,
            "PRIORITY_ABOVE_NORMAL": -7,
            "PRIORITY_HIGH": -14,
            "PRIORITY_HIGHEST": -20,
        },
    }


def _to_js_value(realm: Any, value: Any) -> Any:
    if isinstance(value, dict):
        obj = realm.evaluate_script("({})")
        for k, v in value.items():
            obj.set(k, _to_js_value(realm, v))
        return obj
    if isinstance(value, list):
        arr = realm.evaluate_script("[]")
        push = arr.get("push")
        for item in value:
            realm.call(push, arr, _to_js_value(realm, item))
        return arr
    if value is None:
        return js.Null
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def create(runtime: Runtime) -> js.Object:
    realm = runtime.realm
    binding: Any = realm.evaluate_script("({})")

    def get_hostname() -> str:
        return socket.gethostname()

    def get_cpus() -> Any:
        return _to_js_value(realm, _read_proc_cpus())

    def get_available_parallelism() -> float:
        if hasattr(os, "sched_getaffinity"):
            try:
                return float(len(os.sched_getaffinity(0)))
            except OSError:
                pass
        return float(os.cpu_count() or 1)

    def get_totalmem() -> float:
        return _mem_info()[0]

    def get_freemem() -> float:
        return _mem_info()[1]

    def get_loadavg() -> Any:
        try:
            vals = list(os.getloadavg())
        except (AttributeError, OSError):
            vals = [0.0, 0.0, 0.0]
        return _to_js_value(realm, vals)

    def get_user_info() -> Any:
        if pwd is not None:
            try:
                pw = pwd.getpwuid(os.getuid())
                return _to_js_value(
                    realm,
                    {
                        "uid": pw.pw_uid,
                        "gid": pw.pw_gid,
                        "username": pw.pw_name,
                        "homedir": pw.pw_dir,
                        "shell": pw.pw_shell or None,
                    },
                )
            except KeyError:
                pass
        return _to_js_value(
            realm,
            {
                "uid": -1,
                "gid": -1,
                "username": runtime.env.get("USER")
                or runtime.env.get("USERNAME")
                or "",
                "homedir": _get_homedir(runtime),
                "shell": None,
            },
        )

    binding.set("EOL", "\r\n" if NODE_PLATFORM == "win32" else "\n")
    binding.set("devNull", os.devnull)
    binding.set("endianness", "LE" if sys.byteorder == "little" else "BE")
    binding.set("arch", _get_arch())
    binding.set("type", _get_type())
    binding.set("release", _get_release())
    binding.set("version", _get_version())
    binding.set("machine", _get_machine())
    binding.set("constants", _to_js_value(realm, _get_constants()))

    binding.set(
        "homedir", realm.host_function(lambda: _get_homedir(runtime), "homedir")
    )
    binding.set("tmpdir", realm.host_function(lambda: _get_tmpdir(runtime), "tmpdir"))
    binding.set("hostname", realm.host_function(get_hostname, "hostname"))
    binding.set("cpus", realm.host_function(get_cpus, "cpus"))
    binding.set(
        "availableParallelism",
        realm.host_function(get_available_parallelism, "availableParallelism"),
    )
    binding.set("totalmem", realm.host_function(get_totalmem, "totalmem"))
    binding.set("freemem", realm.host_function(get_freemem, "freemem"))
    binding.set("uptime", realm.host_function(_get_uptime, "uptime"))
    binding.set("loadavg", realm.host_function(get_loadavg, "loadavg"))
    binding.set("userInfo", realm.host_function(get_user_info, "userInfo"))
    return binding
