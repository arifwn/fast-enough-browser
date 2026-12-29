"""``bindings/http_parser.py`` against Node 26.15.0's parser (llhttp):
``tests/data/js-node/http/parser.json``, made by ``make_parser.py`` there.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from fastenough.js.node.bindings.http_parser import Parser

DATA = Path(__file__).parents[3] / "data" / "js-node" / "http"
EXPECTED = json.loads((DATA / "parser.json").read_text(encoding="utf-8"))

# llhttp gives these another position than we do, with the same error.
OTHER_POSITION = {"Pause on PRI/Upgrade", "Expected HTTP/, RTSP/ or ICE/"}


def text(data: Any) -> str:
    if isinstance(data, str):
        return data
    return "".join(p if isinstance(p, str) else p[0] * p[1] for p in data)


def run(case: dict[str, Any], chunks: list[bytes]) -> list[list[Any]]:
    """The events in the oracle's form."""
    response = case["kind"] == "res"
    parser = Parser(response, case.get("max") or 16 * 1024)
    if case.get("head"):
        parser.request_method = "HEAD"
    out: list[list[Any]] = []
    for chunk in chunks:
        for event in parser.execute(chunk):
            name = event[0]
            if name == "headers":
                _, method, url, status, reason, major, minor, raw, keep, up = event
                status, reason = (status, reason) if response else (None, None)
                raw = list(raw)
                out.append(
                    ["H", method, url, status, reason, major, minor, raw, keep, up]
                )
            elif name == "body":
                piece = chunk[event[1] : event[2]].decode("latin-1")
                if out and out[-1][0] == "B":
                    out[-1][1] += piece
                else:
                    out.append(["B", piece])
            elif name == "trailers":
                out.append(["T", list(event[1])])
            elif name == "complete":
                out.append(["C"])
            elif name == "upgrade":
                out.append(["U", chunk[event[1] :].decode("latin-1")])
                return out
            else:
                out.append(["E", *event[1:]])
                return out
    if case.get("eof"):
        for event in parser.finish():
            out.append(["C"] if event[0] == "complete" else ["E", *event[1:]])
    return out


def without_position(events: list[list[Any]]) -> list[list[Any]]:
    return [e[:3] if e[0] == "E" else e for e in events]


@pytest.mark.parametrize("case", EXPECTED["cases"])
def test_case(case: dict[str, Any]) -> None:
    got = run(case, [text(case["data"]).encode("latin-1")])
    wanted = case["events"]
    assert without_position(got) == without_position(wanted)
    if wanted and wanted[-1][0] == "E" and wanted[-1][2] not in OTHER_POSITION:
        # A position within the body of the input: ours may be one off where
        # llhttp stops in the middle of a token.
        assert abs(got[-1][3] - wanted[-1][3]) <= 1


@pytest.mark.parametrize("case", EXPECTED["cases"])
def test_case_cut_anywhere(case: dict[str, Any]) -> None:
    data = text(case["data"]).encode("latin-1")
    if len(data) > 200:
        pytest.skip("long")
    whole = without_position(run(case, [data]))
    if whole and whole[-1][0] == "U":
        return  # what is left over depends on the cut
    for cut in range(len(data) + 1):
        assert without_position(run(case, [data[:cut], data[cut:]])) == whole, cut
    single = [data[i : i + 1] for i in range(len(data))]
    assert without_position(run(case, single)) == whole


@pytest.mark.parametrize("table", EXPECTED["tables"])
def test_every_byte(table: dict[str, Any]) -> None:
    template = table["template"]
    case = {"kind": "res" if template.startswith("HTTP") else "req"}
    wrong = []
    for end, numbers in table["ends"].items():
        wanted = json.loads(end)
        for byte in numbers:
            data = template.replace("@", chr(byte)).encode("latin-1")
            got = run(case, [data])
            last = got[-1] if got else []
            found = last[:3] if last[:1] == ["E"] else ["ok"]
            if found != wanted:
                wrong.append((byte, wanted, found))
    assert not wrong[:5]


@pytest.mark.parametrize(
    ("start", "piece"),
    [
        (b"GET /", b"a"),
        (b"GET / HTTP/1.1\r\nA:", b" "),
        (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1;", b"a"),
    ],
)
def test_a_line_that_never_ends_is_bounded(start: bytes, piece: bytes) -> None:
    parser = Parser(False)
    events = parser.execute(start)
    fed = 0
    while not any(event[0] == "error" for event in events):
        events = parser.execute(piece * 100)
        fed += 100
        assert fed < 100_000
    assert events[0][1] in ("HPE_HEADER_OVERFLOW", "HPE_CHUNK_EXTENSIONS_OVERFLOW")


@pytest.mark.parametrize("before", [b"\r\r", b"\r\n\r", b"\n\r\r\n", b"\r" * 50])
def test_blank_bytes_before_a_request_may_come_one_at_a_time(before: bytes) -> None:
    data = before + b"GET / HTTP/1.1\r\n\r\n"
    parser = Parser(False)
    events = [e for i in range(len(data)) for e in parser.execute(data[i : i + 1])]
    assert [e[0] for e in events] == ["headers", "complete"]
    assert [e[0] for e in Parser(False).execute(data)] == ["headers", "complete"]


def test_a_connect_has_no_body_whatever_its_headers_say() -> None:
    for header in (b"Content-Length: 5", b"Transfer-Encoding: chunked"):
        head = b"CONNECT h:1 HTTP/1.1\r\n" + header + b"\r\n\r\n"
        events = Parser(False).execute(head + b"raw")
        assert [e[0] for e in events] == ["headers", "complete", "upgrade"]
        assert events[-1][1] == len(head)


def test_a_response_with_two_chunked_headers_is_chunked() -> None:
    chunked = b"Transfer-Encoding: chunked\r\n"
    data = b"HTTP/1.1 200 OK\r\n" + 2 * chunked + b"\r\n2\r\nhi\r\n0\r\n\r\n"
    assert [e[0] for e in Parser(True).execute(data)] == [
        "headers",
        "body",
        "complete",
    ]


@pytest.mark.parametrize(
    ("trailer", "code"),
    [
        (b"Content-Length: 5", "HPE_INVALID_CONTENT_LENGTH"),
        (b"Transfer-Encoding: chunked", "HPE_INVALID_TRANSFER_ENCODING"),
        (b"Connection: close", "HPE_CLOSED_CONNECTION"),
    ],
)
def test_framing_headers_in_trailers(trailer: bytes, code: str) -> None:
    data = (
        b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n"
        + trailer
        + b"\r\n\r\nGET / HTTP/1.1\r\n\r\n"
    )
    assert Parser(False).execute(data)[-1][:2] == ("error", code)
