"""What both shells say about a download (the dictionaries of
:meth:`fastenough.driver.Downloads.list`). Stdlib only."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

__all__ = ["RUNNING", "quit_warning", "size_text", "state_text", "summary"]

RUNNING = ("queued", "in_progress")


def size_text(size: float) -> str:
    """``size`` bytes, as people read it."""
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KiB", "MiB", "GiB"):
        size /= 1024
        if size < 1024 or unit == "GiB":
            break
    return f"{size:.1f} {unit}"


def _amount(download: dict[str, Any]) -> str:
    received, total = download["received"], download["total"]
    if total:
        percent = min(100, received * 100 // total)
        return f"{percent}% of {size_text(total)}"
    return size_text(received)


def state_text(download: dict[str, Any]) -> str:
    """One line about where a download is."""
    state = download["state"]
    if state == "queued":
        return "waiting"
    if state == "in_progress":
        speed = download["speed"]
        rate = f", {size_text(speed)}/s" if speed else ""
        return _amount(download) + rate
    if state == "done":
        if download["deleted"]:
            return "deleted"
        return f"done, {size_text(download['received'])}"
    if state == "paused":
        more = "" if download["resumable"] else ", will start over"
        return f"paused at {_amount(download)}{more}"
    if state == "failed":
        return f"failed: {download['error']}"
    return "cancelled"


def summary(downloads: Sequence[dict[str, Any]]) -> str:
    """The running downloads in a line, or ``""`` when there are none."""
    running = [d for d in downloads if d["state"] in RUNNING]
    if not running:
        return ""
    first = next((d for d in running if d["state"] == "in_progress"), running[0])
    more = f" (+{len(running) - 1} more)" if len(running) > 1 else ""
    return f"downloading {first['name']}: {state_text(first)}{more}"


def quit_warning(downloads: Sequence[dict[str, Any]], persistent: bool) -> str:
    """What quitting now does to the running downloads (there is at least
    one); ``persistent`` is :attr:`fastenough.driver.Downloads.persistent`."""
    running = [d for d in downloads if d["state"] in RUNNING]
    count = len(running)
    kept = sum(d["resumable"] for d in running) if persistent else 0
    what = "a download is" if count == 1 else f"{count} downloads are"
    them = "it" if count == 1 else "them"
    if not kept:
        then = "cancel and quit"
    elif kept == count:
        then = f"pause {them} and quit"
    else:
        then = f"quit, pausing {kept} and cancelling {count - kept}"
    return f"{what} running: quit again to {then}"
