"""``tools/render.py --progress``."""

import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).parents[1] / "tools" / "render.py"
HTML = (
    '<img src="x%1b]0;title%07.png"><link rel=stylesheet href="no\x1b[31m.css">'
    '<img src="data:image/png;base64,' + "A" * 4000 + '"><p>hello'
)


def run(tmp_path, *args):
    page = tmp_path / "page.html"
    page.write_text(HTML, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(TOOL), str(page), *args],
        capture_output=True,
        cwd=tmp_path,
        timeout=60,
        check=True,
    )


def test_progress_goes_to_stderr_and_stdout_is_the_same(tmp_path):
    plain = run(tmp_path, "--text")
    shown = run(tmp_path, "--text", "--progress")
    assert shown.stdout == plain.stdout
    lines = shown.stderr.decode().splitlines()
    assert lines[0].startswith("reading ")
    starts = {line.split(" ", 1)[0] for line in lines[1:]}
    assert {"parse-document", "fetch", "style", "layout", "paint"} <= starts
    assert "slowest, by own time:" in lines
    failed = lines[lines.index("failed:") :]
    assert any("ImageDecodeError" in line for line in failed)
    assert any("NetworkError" in line for line in failed)


def test_system_fonts_do_not_change_text_mode(tmp_path):
    assert (
        run(tmp_path, "--text", "--fonts", "system").stdout
        == run(tmp_path, "--text").stdout
    )


def test_progress_hides_control_characters_and_shortens_urls(tmp_path):
    shown = run(tmp_path, "--text", "--progress").stderr
    text = shown.decode()
    assert not any(ord(c) < 32 and c != "\n" for c in text)
    assert "\x7f" not in text
    assert "?[31m.css" in text
    assert "data:image/png;base64,... (4022 characters)" in text
    assert "AAAAAAAAAA" not in text


@pytest.mark.parametrize("args", [(), ("--png", "page.png")])
def test_progress_names_the_file_written(tmp_path, args):
    shown = run(tmp_path, "--progress", *args)
    assert f"writing {args[1] if args else 'out.png'}" in shown.stderr.decode()
