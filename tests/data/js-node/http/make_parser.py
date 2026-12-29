"""Writes parser.json: what Node 26.15.0's parser gives for each input.

python3 make_parser.py   (needs `node`)
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

HERE = Path(__file__).parent

# Inputs given one by one: {kind, data[, max, head, eof]}; `data` may be a list
# of strings and [character, count] runs.
CASES = [
    {"kind": "req", "data": "GET / HTTP/1.1\r\nHost: a\r\n\r\n"},
    {"kind": "req", "data": "\r\n\r\nGET  /a  HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "FOO / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "get / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GE"},
    {"kind": "req", "data": "GEX"},
    {"kind": "req", "data": " GET / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.2\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/2.0\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/0.9\r\n\r\n"},
    {"kind": "req", "data": "GET /\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTX/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1,1\r\n"},
    {"kind": "req", "data": "GET /a\tb HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET /a\x80b HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET /a\x01b HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET x HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET * HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "OPTIONS * HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET http://x/y?z#f HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "CONNECT a:443 HTTP/1.1\r\n\r\nrest"},
    {"kind": "req", "data": "CONNECT /a HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\nHost: a\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nHost: a\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nHost: a\r\n\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nHost: a\rb\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\rx"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nHost : a\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nHo st: a\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\n: a\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nA\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: a\r\n b\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: \t a b \t \r\nY:\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: a\x00b\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: a\x7fb\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: a\x01b\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: \x80ÿ\r\n\r\n"},
    {"kind": "req", "data": "DESCRIBE / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"},
    {"kind": "req", "data": "SOURCE / ICE/1.0\r\n\r\n"},
    {"kind": "req", "data": "GET_PARAMETER / RTSP/1.0\r\n\r\n"},
    {"kind": "req", "data": "QUERY / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET / RTSP/1.0\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1 \r\n\r\n"},
    {"kind": "req", "data": "GET /  HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET\t/ HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET/ HTTP/1.1\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi"},
    {"kind": "res", "data": "HTTP/1.1 200\r\nContent-Length: 0\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 200 \r\nContent-Length: 0\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1  200 OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 20 OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 2000 OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 abc OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 200  a  b \r\n\r\n"},
    {"kind": "res", "data": "ICE/1.0 200 OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 200 OK\nContent-Length: 0\n\n"},
    {"kind": "res", "data": "HTTP/1.1 200 O\x00K\r\n\r\n"},
    {"kind": "res", "data": "HTTP/1.1 099 x\r\n\r\n"},
    {"kind": "res", "data": "\r\nHTTP/1.1 200 OK\r\n\r\n"},
    {"kind": "res", "eof": True, "data": "HTTP/1.1 200 OK\r\n\r\nbody"},
    {
        "kind": "res",
        "eof": True,
        "data": "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nab",
    },
    {"kind": "res", "eof": True, "data": "HTTP/1.1 200 OK\r\n"},
    {"kind": "req", "eof": True, "data": "GET / HTTP/1.1\r\n"},
    {"kind": "req", "eof": True, "data": ""},
    {"kind": "req", "eof": True, "data": "GET / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "eof": True, "data": "G"},
    {"kind": "req", "eof": True, "data": "\r\n"},
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length: 3\r\n\r\nabcGET"},
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nContent-Length: 3\r\nContent-Length: 3\r\n\r\nabc",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nContent-Length: 3\r\nContent-Length: 4\r\n\r\nabcd",
    },
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length: 3, 3\r\n\r\nabc"},
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length: +3\r\n\r\nabc"},
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length: 3a\r\n\r\nabc"},
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length:  3  \r\n\r\nabc"},
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length: \r\n\r\nabc"},
    {"kind": "req", "data": "POST / HTTP/1.1\r\nContent-Length: 3 4\r\n\r\nabc"},
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nContent-Length: 99999999999999999999999\r\n\r\nabc",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nContent-Length: 3\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\nContent-Length: 3\r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: gzip\r\nContent-Length: 3\r\n\r\nabc",
    },
    {"kind": "req", "data": "POST / HTTP/1.1\r\nTransfer-Encoding: gzip\r\n\r\nabc"},
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked, gzip\r\n\r\nabc",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: gzip, chunked\r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: Chunked \r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\nTransfer-Encoding: gzip\r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: xchunked\r\n\r\n0\r\n\r\n",
    },
    {"kind": "req", "data": "POST / HTTP/1.1\r\nTransfer-Encoding:\r\n\r\n0\r\n\r\n"},
    {
        "kind": "res",
        "eof": True,
        "data": "HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip\r\n\r\nabc",
    },
    {
        "kind": "res",
        "eof": True,
        "data": "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked, gzip\r\n\r\nabc",
    },
    {
        "kind": "res",
        "data": "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Length: 1\r\n\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": 'POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3;a=b;c="d e"\r\nabc\r\n0;x\r\nT: 1\r\nU: 2\r\n\r\nGET',
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nA\r\n0123456789\r\n00\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nx\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3 \r\nabc\r\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3 ;a\r\nabc\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n 3\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\nabc\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\rxabc",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabcd\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\n0\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\rx",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\nT : 1\r\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\nT: 1\n\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\nffffffffffffffffffff\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3;\r\nabc\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3;a=\x00\r\nabc\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3;a b\r\nabc\r\n",
    },
    {
        "kind": "req",
        "data": 'POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n3;"\r\nabc\r\n',
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n-3\r\n",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0x3\r\n",
    },
    {"kind": "req", "data": "GET / HTTP/1.1\r\nConnection: close\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nConnection: foo, Close\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.0\r\nConnection: keep-alive\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.0\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nUpgrade: ws\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nConnection: Upgrade\r\n\r\n"},
    {
        "kind": "req",
        "data": "GET / HTTP/1.1\r\nConnection: keep-alive, Upgrade\r\nUpgrade: ws\r\n\r\nrest",
    },
    {
        "kind": "req",
        "data": "POST / HTTP/1.1\r\nConnection: Upgrade\r\nUpgrade: ws\r\nContent-Length: 3\r\n\r\nabcrest",
    },
    {
        "kind": "req",
        "data": "GET / HTTP/1.1\r\nConnection: close\r\n\r\nGET / HTTP/1.1\r\n\r\n",
    },
    {"kind": "req", "data": "GET / HTTP/1.0\r\n\r\nGET / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\n\r\nGET /2 HTTP/1.1\r\n\r\n"},
    {
        "kind": "res",
        "data": "HTTP/1.1 101 S\r\nUpgrade: ws\r\nConnection: upgrade\r\n\r\nxx",
    },
    {
        "kind": "res",
        "data": "HTTP/1.1 200 S\r\nUpgrade: ws\r\nConnection: upgrade\r\nContent-Length: 0\r\n\r\nxx",
    },
    {
        "kind": "res",
        "data": "HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\na",
    },
    {
        "kind": "res",
        "data": "HTTP/1.1 204 No\r\nContent-Length: 5\r\n\r\nHTTP/1.1 200 OK\r\n\r\n",
    },
    {"kind": "res", "data": "HTTP/1.1 304 No\r\n\r\nHTTP/1.1 200 OK\r\n\r\n"},
    {
        "kind": "res",
        "head": True,
        "data": "HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n",
    },
    {
        "kind": "res",
        "data": "HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\nx",
    },
    {"kind": "res", "data": "HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\nabc"},
    {"kind": "res", "data": "HTTP/1.1 100 C\r\n\r\nHTTP/1.1 103 E\r\nLink: a\r\n\r\n"},
    {"kind": "res", "data": "  HTTP/1.1 200 OK\r\n\r\n"},
    {"kind": "res", "data": "HXTP/1.1 200 OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/3.0 200 OK\r\n\r\n"},
    {"kind": "res", "data": "HTTP/11 200 OK\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\n\r\n\r\n\r\nGET / HTTP/1.1\r\n\r\n"},
    {"kind": "req", "max": 14, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 15, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 16, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 17, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 18, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 19, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 20, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 21, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "max": 22, "data": "GET /abcdefg HTTP/1.1\r\nAB: cdefgh\r\n\r\n"},
    {"kind": "req", "data": ["GET /", ["a", 16382], " HTTP/1.1\r\n\r\n"]},
    {"kind": "req", "data": ["GET /", ["a", 16384], " HTTP/1.1\r\n\r\n"]},
    {
        "kind": "req",
        "data": ["GET / HTTP/1.1\r\nA: ", ["a", 16380], "\r\nB: b\r\n\r\n"],
    },
    {
        "kind": "req",
        "data": [
            "GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1;",
            ["a", 20000],
            "\r\n",
        ],
    },
    {
        "kind": "req",
        "max": 40,
        "data": "GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\nA: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\r\n\r\n",
    },
    {"kind": "req", "max": 8, "data": "GET / HTTP/1.1\r\nA: a\r\n"},
    {"kind": "req", "data": "GET a://u@h@x HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET a://h/ HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET http: HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET http:// HTTP/1.1\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\n x: y\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX: y\r\n\tz\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nX:\r\n y\r\n\r\n"},
    {"kind": "req", "data": "GET / HTTP/1.1\r\nContent-Length: 1\r\n x\r\n\r\n"},
]

# Each `@` stands for each of the 256 bytes in turn.
TEMPLATES = [
    "GET /@ HTTP/1.1\r\n\r\n",
    "GET /?@ HTTP/1.1\r\n\r\n",
    "GET /#@ HTTP/1.1\r\n\r\n",
    "GET /#a@ HTTP/1.1\r\n\r\n",
    "GET @ HTTP/1.1\r\n\r\n",
    "GET a@ HTTP/1.1\r\n\r\n",
    "GET a:@ HTTP/1.1\r\n\r\n",
    "GET a:/@ HTTP/1.1\r\n\r\n",
    "GET a://@ HTTP/1.1\r\n\r\n",
    "GET a://h@ HTTP/1.1\r\n\r\n",
    "CONNECT @ HTTP/1.1\r\n\r\n",
    "CONNECT h@ HTTP/1.1\r\n\r\n",
    "GET / HTTP/1.1\r\nA@: v\r\n\r\n",
    "GET / HTTP/1.1\r\nA: @\r\n\r\n",
    "GET / HTTP/1.1\r\nA: v@\r\n\r\n",
    "HTTP/1.1 @00 OK\r\n\r\n",
    "HTTP/1.1 200@OK\r\n\r\n",
    "HTTP/1.1 200 O@K\r\n\r\n",
    "HTTP/1.@ 200 OK\r\n\r\n",
    "HTTP@1.1 200 OK\r\n\r\n",
    "GET / HTTP/1.1@\r\n\r\n",
    "GET / @TTP/1.1\r\n\r\n",
    "GET / HTTP/1.1\r\nContent-Length: 1@\r\n\r\nx",
    "GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n1@\r\nx\r\n0\r\n\r\n",
]


def text(data):
    if isinstance(data, str):
        return data
    return "".join(p if isinstance(p, str) else p[0] * p[1] for p in data)


def node(cases):
    command = ["node", "--expose-internals", "--no-warnings", "parser_oracle.js"]
    out = subprocess.run(
        command,
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        check=True,
        cwd=HERE,
    )
    return json.loads(out.stdout)


def kind(template):
    return "res" if template.startswith("HTTP") else "req"


def main():
    results = node([{**c, "data": text(c["data"])} for c in CASES])
    cases = [{**c, "events": r} for c, r in zip(CASES, results, strict=True)]
    tables = []
    for template in TEMPLATES:
        inputs = [
            {"kind": kind(template), "data": template.replace("@", chr(i))}
            for i in range(256)
        ]
        groups = {}
        for byte, events in enumerate(node(inputs)):
            last = events[-1] if events else []
            end = last[:3] if last[:1] == ["E"] else ["ok"]
            groups.setdefault(json.dumps(end), []).append(byte)
        tables.append({"template": template, "ends": groups})
    body = json.dumps({"cases": cases, "tables": tables}, separators=(",", ":"))
    (HERE / "parser.json").write_text(body + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
