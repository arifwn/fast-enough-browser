import subprocess
import sys

from fastenough import execute_from_command_line


def test_execute_from_command_line_prints_placeholder(capsys):
    execute_from_command_line([])

    assert capsys.readouterr().out == "coming soon...\n"


def test_module_is_runnable():
    result = subprocess.run(
        [sys.executable, "-m", "fastenough"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "coming soon...\n"
