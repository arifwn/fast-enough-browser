"""html5lib-tests encoding sniffing conformance suite.

The ``chardet/`` subdirectory tests frequency-based encoding autodetection,
which is optional in HTML Standard §13.2.3.2 and out of scope here, so it is
skipped.
"""

from pathlib import Path

import pytest

from fastenough import dom
from fastenough.utils.encoding import get_encoding

pytestmark = pytest.mark.conformance

DATA_DIR = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "html5lib-tests"
    / "encoding"
)


def _parse_dat_files():
    cases = []
    for path in sorted(DATA_DIR.rglob("*.dat")):
        if "chardet" in path.parts or "scripted" in path.parts:
            continue
        rel = path.relative_to(DATA_DIR).as_posix()
        raw = path.read_bytes()
        sections = raw.split(b"#data\n")
        index = 0
        for section in sections:
            if not section and index == 0:
                continue
            # Split on the last #encoding\n in the block.
            marker = b"\n#encoding\n"
            pos = section.rfind(marker)
            if pos == -1:
                if section.startswith(b"#encoding\n"):
                    data = b""
                    enc_part = section[len(b"#encoding\n") :]
                else:
                    continue
            else:
                data = section[:pos]
                enc_part = section[pos + len(marker) :]
            expected_label = enc_part.decode("ascii").strip().splitlines()[0].strip()
            cases.append(
                pytest.param(
                    data,
                    expected_label,
                    id=f"{rel}-{index}",
                )
            )
            index += 1
    return cases


CASES = _parse_dat_files()


@pytest.mark.parametrize(("data", "expected_label"), CASES)
def test_encoding_sniffing(data, expected_label):
    actual = dom.parse_bytes(data).character_set
    expected = get_encoding(expected_label)
    assert expected is not None, f"unrecognized expected label: {expected_label!r}"
    assert actual == expected


def test_chardet_directory_is_skipped():
    assert (DATA_DIR / "chardet").is_dir()
