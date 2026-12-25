"""Phase 3 tests: wl_keyboard, key repeat, XKB keymap parser and keysym table."""

from __future__ import annotations

import gzip
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fastenough.ui.loop import EventLoop
from fastenough.ui.wayland import (
    MOD_CONTROL,
    MOD_LOCK,
    MOD_MOD1,
    MOD_MOD2,
    MOD_MOD5,
    MOD_SHIFT,
    KeyEvent,
    Keymap,
    XkbParseError,
    is_dead_keysym,
    keysym_name,
    keysym_to_text,
)

_ROOT = Path(__file__).resolve().parents[3]
_DATA = Path(__file__).resolve().parent / "data"
_XKB_HEADER = Path("/usr/include/xkbcommon/xkbcommon-keysyms.h")


def _load_keysym_tool():
    spec = importlib.util.spec_from_file_location(
        "update_keysyms", _ROOT / "tools/update_keysyms.py"
    )
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    # Python 3.11 to 3.13 dataclasses look the module up in sys.modules.
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        del sys.modules[spec.name]
    return mod


@pytest.mark.skipif(
    not _XKB_HEADER.is_file(), reason="xkbcommon-keysyms.h not installed"
)
def test_keysyms_data_matches_generator() -> None:
    tool = _load_keysym_tool()
    expected = tool.build(_XKB_HEADER.read_text(encoding="utf-8"))
    actual = (_ROOT / "src/fastenough/ui/wayland/data/keysyms.tsv.gz").read_bytes()
    # The gzip header's OS byte differs between Python versions.
    assert gzip.decompress(actual) == gzip.decompress(expected)


def test_unicode_keysym_range_and_dead_keys() -> None:
    assert keysym_to_text(0x010020BD) == "₽"
    assert keysym_to_text(0x0101F600) == "😀"
    assert keysym_name(0x010020BD) == "U20BD"
    assert keysym_to_text(0x20AC) == "€"
    assert keysym_to_text(0x06C1) == "\u0430"  # Cyrillic small a
    assert keysym_to_text(0xFF1B) == "\x1b"
    assert keysym_to_text(0xFF0D) == "\r"
    assert is_dead_keysym(0xFE51)
    assert keysym_to_text(0xFE51) == ""
    assert keysym_to_text(0) == ""


# Evdev keycodes: ESC=1, AE01=2, AE08=9, AD01=16, AD02=17, AD03=18, AD06=21,
# AC01=30, AC02=31, AC11=40, AB01=44, LFSH=42, FK01=59, KP7=71
@pytest.mark.parametrize(
    ("filename", "cases"),
    [
        (
            "us.xkb",
            [
                # (evdev, group, depressed, latched, locked, expected_ks, expected_text)
                (30, 0, 0, 0, 0, 0x0061, "a"),
                (30, 0, MOD_SHIFT, 0, 0, 0x0041, "A"),
                (30, 0, 0, 0, MOD_LOCK, 0x0041, "A"),
                (30, 0, MOD_SHIFT, 0, MOD_LOCK, 0x0061, "a"),
                (2, 0, 0, 0, 0, 0x0031, "1"),
                (2, 0, MOD_SHIFT, 0, 0, 0x0021, "!"),
                (2, 0, 0, 0, MOD_LOCK, 0x0031, "1"),
                (1, 0, 0, 0, 0, 0xFF1B, "\x1b"),
                (59, 0, MOD_CONTROL | MOD_MOD1, 0, 0, 0x1008FE01, ""),
                (71, 0, 0, 0, 0, 0xFF95, ""),
                (71, 0, 0, 0, MOD_MOD2, 0xFFB7, "7"),
            ],
        ),
        (
            "us-dvorak.xkb",
            [
                (16, 0, 0, 0, 0, 0x0027, "'"),
                (16, 0, MOD_SHIFT, 0, 0, 0x0022, '"'),
                (17, 0, 0, 0, 0, 0x002C, ","),
                (18, 0, 0, 0, 0, 0x002E, "."),
                (31, 0, 0, 0, 0, 0x006F, "o"),
                (31, 0, 0, 0, MOD_LOCK, 0x004F, "O"),
            ],
        ),
        (
            "de.xkb",
            [
                (16, 0, 0, 0, 0, 0x0071, "q"),
                (16, 0, MOD_MOD5, 0, 0, 0x0040, "@"),
                (18, 0, MOD_MOD5, 0, 0, 0x20AC, "€"),
                (17, 0, MOD_MOD5, 0, 0, 0x0100017F, "\u017f"),  # Latin small long s
                # FOUR_LEVEL_SEMIALPHABETIC preserves Lock at level 3
                (17, 0, MOD_MOD5, 0, MOD_LOCK, 0x0053, "S"),
                (21, 0, 0, 0, 0, 0x007A, "z"),
                (44, 0, 0, 0, 0, 0x0079, "y"),
            ],
        ),
        (
            "fr.xkb",
            [
                (16, 0, 0, 0, 0, 0x0061, "a"),
                (17, 0, 0, 0, 0, 0x007A, "z"),
                (30, 0, 0, 0, 0, 0x0071, "q"),
                (16, 0, MOD_MOD5, 0, 0, 0x00E6, "æ"),
                (16, 0, MOD_SHIFT | MOD_MOD5, 0, 0, 0x00C6, "Æ"),
                # FOUR_LEVEL_ALPHABETIC maps Lock+LevelThree directly to level 4
                (16, 0, MOD_MOD5, 0, MOD_LOCK, 0x00C6, "Æ"),
                (18, 0, MOD_MOD5, 0, 0, 0x20AC, "€"),
            ],
        ),
        (
            "ru.xkb",
            [
                (16, 0, 0, 0, 0, 0x06CA, "й"),
                (16, 0, MOD_SHIFT, 0, 0, 0x06EA, "Й"),
                (30, 0, 0, 0, 0, 0x06C6, "ф"),
                (9, 0, MOD_MOD5, 0, 0, 0x010020BD, "₽"),
            ],
        ),
        (
            "us-intl.xkb",
            [
                (16, 0, MOD_MOD5, 0, 0, 0x00E4, "ä"),
                (17, 0, MOD_MOD5, 0, 0, 0x00E5, "å"),
                (18, 0, MOD_MOD5, 0, 0, 0x00E9, "é"),
                (40, 0, 0, 0, 0, 0xFE51, ""),  # dead_acute
            ],
        ),
        (
            "us-ru.xkb",
            [
                (16, 0, 0, 0, 0, 0x0071, "q"),
                (16, 1, 0, 0, 0, 0x06CA, "й"),
                (16, 1, MOD_SHIFT, 0, 0, 0x06EA, "Й"),
                (9, 1, MOD_MOD5, 0, 0, 0x010020BD, "₽"),
                # Group wrapping: <ESC> only defines group 1 -> group=1 wraps to 0
                (1, 1, 0, 0, 0, 0xFF1B, "\x1b"),
            ],
        ),
        (
            "gnome-keymap.txt",
            [
                (16, 0, 0, 0, 0, 0x0071, "q"),
                (16, 1, 0, 0, 0, 0x0027, "'"),
                (16, 1, MOD_SHIFT, 0, 0, 0x0022, '"'),
                (31, 1, 0, 0, 0, 0x006F, "o"),
                (1, 1, 0, 0, 0, 0xFF1B, "\x1b"),
            ],
        ),
    ],
)
def test_recorded_keymaps_lookup(filename: str, cases: list[tuple]) -> None:
    km = Keymap.parse((_DATA / filename).read_text(encoding="utf-8"))
    for evdev, group, depressed, latched, locked, exp_ks, exp_text in cases:
        res = km.lookup(
            evdev,
            group=group,
            depressed=depressed,
            latched=latched,
            locked=locked,
        )
        assert res.keysym == exp_ks, f"{filename} evdev={evdev} g={group}"
        assert res.text == exp_text, f"{filename} evdev={evdev} g={group}"


@pytest.mark.skipif(shutil.which("xkbcli") is None, reason="xkbcli not installed")
def test_virtual_modifiers_match_xkbcli_modmaps() -> None:
    out = subprocess.check_output(
        [
            "xkbcli",
            "compile-keymap",
            "--layout",
            "us,ru",
            "--variant",
            ",",
            "--modmaps",
        ],
        text=True,
    )
    expected: dict[str, int] = {}
    in_vmods = False
    for line in out.splitlines():
        if "# Virtual modifiers" in line:
            in_vmods = True
            continue
        if in_vmods:
            if not line.strip():
                break
            name, _, rest = line.strip().partition(":")
            val = int(rest.split("#", 1)[0].strip(), 16)
            expected[name] = val

    km = Keymap.parse((_DATA / "us-ru.xkb").read_text(encoding="utf-8"))
    assert km.virtual_modifiers == expected


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "not a keymap;",
        "xkb_keymap { xkb_keycodes { <ESC> = 9;",
        "xkb_keymap { xkb_symbols { key <ESC> { [ Escape ] }; }; };",  # no keycodes
        "xkb_keymap { xkb_keycodes { <ESC> = 9; }; };",  # no symbols
        "xkb_keymap { " + ("{" * 30) + ("}" * 30) + " };",  # deep braces
        'xkb_keymap { xkb_keycodes "unterminated {}; };',
        "xkb_keymap { /* unterminated comment };",
        "xkb_keymap { xkb_keycodes { <TOOLONG" + ("A" * 80) + "> = 9; }; };",
        "x" * (3 * 1024 * 1024),  # huge
    ],
)
def test_hostile_keymaps_fail_cleanly(bad_input: str) -> None:
    with pytest.raises(XkbParseError):
        Keymap.parse(bad_input)


def test_hostile_keymap_invalid_utf8_fails_cleanly() -> None:
    with pytest.raises(XkbParseError):
        Keymap.from_bytes(b"\xff\xfe\xfd\x00")


def test_wl_keyboard_events_modifiers_and_key_repeat(display_factory) -> None:
    disp, comp = display_factory(seat_capabilities=2)
    kb_oid = disp.seat.keyboard_oid
    assert kb_oid is not None

    win = disp.create_window(width=300, height=200)
    comp.process()

    km_bytes = (_DATA / "gnome-keymap.txt").read_bytes() + b"\x00"
    r_fd, w_fd = os.pipe()
    # Use a memfd so mmap(size) works cleanly as on a real compositor.
    km_fd = os.memfd_create("test-keymap")
    try:
        os.ftruncate(km_fd, len(km_bytes))
        os.write(km_fd, km_bytes)
        os.lseek(km_fd, 0, os.SEEK_SET)
        comp.send_event(kb_oid, "keymap", 1, km_fd, len(km_bytes), fds=(km_fd,))
    finally:
        os.close(km_fd)
        os.close(r_fd)
        os.close(w_fd)

    events: list[KeyEvent] = []
    disp.seat.on_key = events.append

    comp.send_event(kb_oid, "repeat_info", 50, 20)  # 50 Hz (20 ms), 20 ms delay
    comp.send_event(kb_oid, "enter", 200, win.surface_oid, b"")
    comp.send_event(kb_oid, "modifiers", 201, 0, 0, 0, 1)  # group 1 = Dvorak
    disp.handle()

    # Drive key repeat on EventLoop timers, then release stops repeat.
    with EventLoop() as loop:
        disp.attach(loop)
        comp.send_event(kb_oid, "key", 202, 1000, 16, 1)  # AD01 -> '\'' in Dvorak
        disp.handle()

        assert len(events) == 1
        assert events[0].text == "'"
        assert events[0].keysym_name == "apostrophe"  # not the key's name, AD01
        assert events[0].group == 1
        assert not events[0].repeated

        def _check_repeat() -> None:
            if sum(1 for e in events if e.repeated) >= 2:
                checker.cancel()
                # Release the key; verify no more repeats fire.
                comp.send_event(kb_oid, "key", 203, 1060, 16, 0)
                disp.handle()
                count_at_release = len(events)
                loop.call_later(0.06, lambda: _finish(count_at_release))

        def _finish(count_at_release: int) -> None:
            # Only the release event itself should be added after release.
            assert len(events) == count_at_release
            assert events[-1].pressed is False
            loop.stop()

        checker = loop.call_every(0.015, _check_repeat)
        safety = loop.call_later(1.0, loop.stop)
        loop.run()
        checker.cancel()
        safety.cancel()

    assert sum(1 for e in events if e.repeated) >= 2

    # Leave resets modifiers/focus and stops any repeat.
    comp.send_event(kb_oid, "modifiers", 204, MOD_SHIFT, 0, 0, 1)
    comp.send_event(kb_oid, "key", 205, 1200, 31, 1)  # AC02 = O (Shift in Dvorak)
    disp.handle()
    assert events[-1].text == "O"

    # Modifier key itself (LFSH = 42) does not repeat.
    assert disp.seat.keymap is not None
    assert not disp.seat.keymap.key_repeats(42)
    assert disp.seat.keymap.key_repeats(31)

    comp.send_event(kb_oid, "leave", 206, win.surface_oid)
    disp.handle()
    assert disp.seat.keyboard_focus_surface is None
    assert disp.seat.modifiers == (0, 0, 0, 0)
