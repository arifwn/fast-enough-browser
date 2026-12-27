"""The message format between the browser and the engine process (ADR 0021)."""

import json
import random
import struct

import pytest

from fastenough.driver.page import PageSession
from fastenough.renderer import TextGrid
from fastenough.sandbox import _cells
from fastenough.sandbox._api import METHODS
from fastenough.sandbox._messages import (
    FROM_ENGINE,
    HEADER,
    MAX_ENGINE_JSON,
    MAX_ENGINE_VALUES,
    TO_ENGINE,
    MessageError,
    MessageReader,
    encode,
)
from fastenough.sandbox._schema import MAX_WIDE_TEXT

REACTION = {
    "changed": True,
    "navigate": {
        "method": "POST",
        "url": "http://h/é",
        "body": b"a=1",
        "content_type": "text/plain",
        "referrer": None,
        "target": "_blank",
    },
    "handled": True,
    "hover_link": None,
    "cursor": "default",
    "options": [{"label": "a", "group": None, "disabled": False, "selected": True}],
    "message": None,
    "scroll_x": 0.0,
    "scroll_y": 1.5,
    "scroll_row": 0,
    "focus": {"tag": "input", "type": "text", "link": None, "value": "v", "caret": 1},
    "matches": 0,
    "match": -1,
    "selection": False,
}
PIXELS = {
    "width": 2,
    "height": 1,
    "scale": 1.0,
    "rgba": bytes(range(8)),
    "scroll_x": 0,
    "scroll_y": 0,
    "content_width": 2,
    "content_height": 1,
}
CELLS = {
    "columns": 1,
    "width": 1,
    "truncated": False,
    "canvas": [18, 18, 18],
    "rows": [[["a", [1, 2, 3], None, 1, 1]]],
    "links": [[1, "http://h/"]],
    "scroll_row": 0,
    "total_rows": 1,
    "images": [{"width": 1, "height": 1, "rgba": b"abcd"}],
    "placements": [
        {
            "row": 0,
            "column": 0,
            "rows": 1,
            "columns": 1,
            "source": [0, 0, 1, 1],
            "image": 0,
        }
    ],
}
REPORT = {
    "platform": "linux",
    "sufficient": True,
    "no_new_privs": True,
    "landlock_abi": 6,
    "landlock_handled": ["execute"],
    "landlock_missing": [],
    "seccomp": True,
    "seccomp_arch": "x86_64",
    "limits": [["RLIMIT_AS", 1, 2]],
    "not_applied": [],
}
FONTS = {
    "files": 1,
    "tables": [[b"maxp", b"cmap"]],
    "faces": [
        {
            "family": "A",
            "weight": 400,
            "width": 5,
            "style": "normal",
            "file": 0,
            "index": 0,
            "names": ["A"],
            "coverage": 0,
        }
    ],
}


def result(method, value, **extra):
    return {
        "type": "result",
        "id": 1,
        "method": method,
        "ok": True,
        "value": value,
        "error": None,
        "cancelled": False,
        "memory": False,
        **extra,
    }


FROM_EXAMPLES = [
    {"type": "ready", "report": REPORT},
    {"type": "fetch", "id": 2, "url": "http://h/a.css"},
    {"type": "font", "id": 3, "file": 0},
    {
        "type": "progress",
        "phase": "step",
        "work": "layout",
        "work_id": 1,
        "parent": None,
        "resource": None,
        "done": 1,
        "total": 2,
        "elapsed": 0.5,
        "error": None,
        "cached": False,
    },
    {"type": "error", "text": "boom"},
    result("open", None),
    result("frame_pixels", PIXELS),
    result("frame_cells", CELLS),
    result(
        "advance_animations",
        {
            "changed": True,
            "next_ms": 100,
            "patches": [{"x": 0, "y": 1, "width": 1, "height": 1, "rgba": bytes(4)}],
            "segments": [[0, 1]],
            "images": [{"image": 0, "width": 1, "height": 1, "rgba": bytes(4)}],
            "rows": [[["a", None, [0, 0, 0], 16, 0]]],
        },
    ),
    result("scroll_by", REACTION),
    result("info", None, ok=False, error="nope"),
    result(
        "refresh",
        {"delay": 1.0, "request": REACTION["navigate"]},
    ),
    result("subresources", [{"url": "http://h/x.png", "kind": "image"}]),
    result(
        "info",
        {
            "url": "http://h/",
            "title": "t",
            "status": 200,
            "content_type": None,
            "left": {"scroll_x": 0, "scroll_y": 1},
        },
    ),
    result("scroll_position", {"scroll_x": 0, "scroll_y": 1}),
    result("go_to", None),
]

ARGUMENTS = {
    "frame_pixels": {"width": 1, "height": 1, "full_page": True},
    "set_color_scheme": {"scheme": "dark"},
    "frame_cells": {"columns": 80, "rows": None, "graphics": True},
    "restore_scroll": {"x": 0, "y": 1.5},
    "advance_animations": {"elapsed_ms": 100},
    "go_to": {"url": "http://h/#a"},
    "resources_arrived": {"urls": ["http://h/a.png"]},
    "scroll_to": {"x": 0, "y": 0},
    "scroll_by": {"dx": 0, "dy": 1},
    "pointer_down": {"x": 1, "y": 1, "cells": True},
    "pointer_up": {"x": 1, "y": 1},
    "pointer_move": {"x": 1, "y": 1},
    "key": {"name": "Tab", "shift": True},
    "text": {"string": "a"},
    "choose": {"index": 0},
    "context_url": {"which": "link"},
    "find": {"query": "x"},
    "find_next": {"backwards": True},
}

TO_EXAMPLES = [
    {"type": "init", "fonts": None, "memory_limit": None},
    {"type": "init", "fonts": FONTS, "memory_limit": 1 << 30},
    {
        "type": "open",
        "id": 1,
        "url": "http://h/",
        "status": 200,
        "headers": [["Content-Type", "text/html"]],
        "width": 800.0,
        "height": 600.0,
        "color_scheme": "dark",
    },
    {"type": "body", "data": b"<p>x"},
    {"type": "body_end"},
    *(
        {"type": "call", "id": 1, "method": name, "args": ARGUMENTS.get(name, {})}
        for name in METHODS
    ),
    {
        "type": "response",
        "id": 1,
        "kind": "resource",
        "data": b"p{}",
        "content_type": "text/css",
        "error": None,
    },
    {
        "type": "response",
        "id": 2,
        "kind": "pending",
        "data": None,
        "content_type": None,
        "error": None,
    },
    {"type": "font", "id": 1, "data": b"f", "error": None},
    {"type": "cancel", "id": 1},
    {"type": "quit"},
]


def test_every_type_has_an_example():
    assert {m["type"] for m in TO_EXAMPLES} == set(TO_ENGINE)
    assert {m["type"] for m in FROM_EXAMPLES} == set(FROM_ENGINE)


def round_trip(table, message, step=None):
    data = encode(table, message)
    reader = MessageReader(table)
    if step is None:
        messages = reader.feed(data)
    else:
        messages = [
            m
            for i in range(0, len(data), step)
            for m in reader.feed(data[i : i + step])
        ]
    assert len(messages) == 1
    assert reader.buffered == 0
    return messages[0]


@pytest.mark.parametrize(
    ("table", "message"),
    [(TO_ENGINE, m) for m in TO_EXAMPLES] + [(FROM_ENGINE, m) for m in FROM_EXAMPLES],
)
def test_round_trip(table, message):
    assert round_trip(table, message) == message
    assert round_trip(table, message, step=1) == message


def test_several_messages_in_one_read():
    data = encode(TO_ENGINE, {"type": "quit"}) * 3
    assert len(MessageReader(TO_ENGINE).feed(data)) == 3


def raw(body, blob=b""):
    text = body if isinstance(body, bytes) else json.dumps(body).encode()
    return HEADER.pack(len(text), len(blob)) + text + blob


def refused(data, table=FROM_ENGINE, **limits):
    with pytest.raises(MessageError):
        MessageReader(table, **limits).feed(data)


def test_truncated_messages_wait_and_never_appear():
    data = encode(FROM_ENGINE, result("frame_pixels", PIXELS))
    for end in range(len(data)):
        assert MessageReader(FROM_ENGINE).feed(data[:end]) == []


@pytest.mark.parametrize(
    "header", [(2**32 - 1, 0), (10, 2**32 - 1), (0, 0), (100, 0), (10, 101)]
)
def test_oversized_lengths_are_refused_before_anything_is_kept(header):
    reader = MessageReader(FROM_ENGINE, max_json=50, max_blob=100)
    with pytest.raises(MessageError):
        reader.feed(HEADER.pack(*header))
    assert reader.buffered == HEADER.size


def with_(method, value, **changes):
    message = result(method, value)
    message.update(changes)
    return message


def pixels(**changes):
    return {**PIXELS, **changes}


def wire(message):
    """``message`` as the JSON and bytes of a well-formed ``result``."""
    data = encode(FROM_ENGINE, message)
    n, _ = HEADER.unpack_from(data)
    return json.loads(data[HEADER.size : HEADER.size + n]), data[HEADER.size + n :]


@pytest.mark.parametrize(
    "change",
    [
        lambda body: body.update(extra=1),
        lambda body: body.pop("id"),
        lambda body: body.update(id="1"),
        lambda body: body.update(id=True),
        lambda body: body.update(id=-1),
        lambda body: body.update(type="nonsense"),
        lambda body: body.update(type=["result"]),
        lambda body: body.update(method="close"),
        lambda body: body["value"].update(width=3),
        lambda body: body["value"].update(height=0),
        lambda body: body["value"].update(scale="1"),
        lambda body: body["value"].update(scroll_x=10**30),
        lambda body: body["value"].update(rgba={"$b": [0, 4]}),
        lambda body: body["value"].update(rgba={"$b": [4, 4]}),
        lambda body: body["value"].update(rgba={"$b": [0, 8], "x": 1}),
        lambda body: body["value"].update(rgba="abc"),
    ],
    ids=[f"change{i}" for i in range(16)],
)
def test_wrong_values_are_refused(change):
    body, blob = wire(result("frame_pixels", PIXELS))
    change(body)
    refused(raw(body, blob))


def test_bytes_nothing_names_are_refused():
    body, blob = wire(result("frame_pixels", PIXELS))
    refused(raw(body, blob + b"x"))


@pytest.mark.parametrize(
    "text",
    [
        b"",
        b"[]",
        b"1",
        b"{",
        b'{"type": "error", "text": NaN}',
        b'{"type": "error", "text": "a", "text": "b"}',
        b"\xff\xfe{}",
        b"[" * 100_000 + b"]" * 100_000,
        b'{"type":"error","text":' + b"[" * 100_000 + b"]" * 100_000 + b"}",
        b'{"type":"progress","elapsed":1e999}',
        b'{"type":"error","text":' + b"1" * 10_000 + b"}",
    ],
)
def test_bad_json_is_refused(text):
    if not text:
        refused(HEADER.pack(0, 0))
    else:
        refused(raw(text))


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_non_finite_numbers_are_refused(number):
    body, blob = wire(result("scroll_position", {"scroll_x": 0, "scroll_y": 1}))
    text = json.dumps(body).replace('"scroll_y": 1', f'"scroll_y": {number}')
    refused(raw(text.encode(), blob))


def test_huge_strings_are_refused():
    refused(raw({"type": "error", "text": "x" * (5 * 1024 * 1024)}))
    with pytest.raises(MessageError):
        encode(FROM_ENGINE, {"type": "error", "text": "x" * (5 * 1024 * 1024)})


@pytest.mark.parametrize(
    "bad",
    [
        {**REACTION, "scroll_x": float("nan")},
        {**REACTION, "scroll_x": float("inf")},
        {**REACTION, "extra": 1},
        {**REACTION, "cursor": "wait"},
    ],
)
def test_bad_values_cannot_be_sent(bad):
    with pytest.raises(MessageError):
        encode(FROM_ENGINE, result("scroll_to", bad))


@pytest.mark.parametrize("name", ["", "a.zip"])
def test_a_download_link_is_said_of_a_reaction_and_its_focus(name):
    value = {**REACTION, "hover_download": name}
    value["focus"] = {**REACTION["focus"], "download": name}
    assert encode(FROM_ENGINE, result("pointer_move", value))


@pytest.mark.parametrize(
    "bad",
    [
        {**REACTION, "hover_download": None},
        {**REACTION, "hover_download": "a" * 1001},
        {**REACTION, "focus": {**REACTION["focus"], "download": 1}},
    ],
)
def test_a_bad_download_name_cannot_be_sent(bad):
    with pytest.raises(MessageError):
        encode(FROM_ENGINE, result("pointer_move", bad))


def test_cells_are_checked():
    for cell in (
        ["a", None, None, 1],
        ["a", [1, 2], None, 0, 0],
        ["a", [1, 2, 256], None, 0, 0],
        ["a", None, None, 32, 0],
        [1, None, None, 0, 0],
        ["a", None, None, 0, -1],
    ):
        value = {**CELLS, "rows": [[cell]]}
        with pytest.raises(MessageError):
            encode(FROM_ENGINE, result("frame_cells", value))
    value = {**CELLS, "images": []}
    with pytest.raises(MessageError):
        encode(FROM_ENGINE, result("frame_cells", value))


def test_random_bytes_never_crash_the_reader():
    generator = random.Random(1)
    good = encode(FROM_ENGINE, result("frame_cells", CELLS))
    for _ in range(2000):
        if generator.random() < 0.5:
            data = generator.randbytes(generator.randrange(60))
            data = HEADER.pack(generator.randrange(40), generator.randrange(40)) + data
        else:
            changed = bytearray(good)
            for _ in range(generator.randrange(1, 4)):
                changed[generator.randrange(len(changed))] = generator.randrange(256)
            data = bytes(changed)
        reader = MessageReader(FROM_ENGINE, max_json=4096, max_blob=4096)
        try:
            reader.feed(data)
        except MessageError:
            continue
        assert reader.buffered <= len(data)


def answer(value, method="info", blob=b""):
    """A ``result`` with ``value`` as its JSON text, as an engine could write."""
    text = (
        f'{{"type":"result","id":1,"method":"{method}","ok":true,"value":{value},'
        '"error":null,"cancelled":false,"memory":false}'
    )
    return raw(text.encode(), blob)


@pytest.mark.parametrize("item", ["0", "1.5", '"ab"', "{}", "[0]", '{"":0}'], ids=repr)
def test_json_of_many_values_is_refused(item):
    """JSON takes many times its size in memory: its bytes and values are few."""

    def many(n):
        return answer("[" + ",".join([item] * n) + "]")

    with pytest.raises(MessageError, match="a message of"):
        MessageReader(FROM_ENGINE).feed(
            many(MAX_ENGINE_JSON // len(item))[: HEADER.size]
        )
    with pytest.raises(MessageError, match="too many values"):
        MessageReader(FROM_ENGINE).feed(many(MAX_ENGINE_VALUES + 1))


def test_the_engine_cannot_send_what_it_would_be_refused():
    links = [[n, "u"] for n in range(MAX_ENGINE_VALUES // 2)]
    with pytest.raises(MessageError, match="too large"):
        encode(FROM_ENGINE, result("frame_cells", {**CELLS, "links": links}))


def through(message):
    (received,) = MessageReader(FROM_ENGINE).feed(encode(FROM_ENGINE, message))
    return received


def test_long_strings_travel_as_bytes():
    url = "data:text/html," + "a" * (4 * 1024 * 1024) + "\udc80é"
    info = result(
        "info",
        {
            "url": url,
            "title": "é" * 5000,
            "status": 200,
            "content_type": None,
            "left": None,
        },
    )
    data = encode(FROM_ENGINE, info)
    assert HEADER.unpack_from(data)[0] < 1000
    assert through(info) == info


def test_wide_text_has_a_budget():
    piece = "é".encode() * (MAX_WIDE_TEXT // 2 + 1)
    value = f'{{"url":{{"$b":[0,{len(piece)}]}},"title":"","status":200,'
    value += '"content_type":null,"left":null}'
    with pytest.raises(MessageError, match="too much text"):
        MessageReader(FROM_ENGINE).feed(answer(value, blob=piece))


@pytest.mark.parametrize("piece", [b"\xff" * 3000, b"a" * 5000], ids=["utf8", "long"])
def test_bad_long_strings_are_refused(piece):
    text = '{"type":"progress","phase":"step","work":"w","work_id":1,"parent":null,'
    text += f'"resource":{{"$b":[0,{len(piece)}]}},"done":null,"total":null,'
    text += '"elapsed":0,"error":null,"cached":false}'
    refused(raw(text.encode(), piece))


def test_a_large_frame_of_cells_round_trips():
    html = "".join(
        f"<p><a href=/{n}><b>link {n}</b></a> <span style='color:#{n % 1000:03}'>"
        f"wide 漢字 é text</span></p>"
        for n in range(1500)
    )
    page = PageSession("http://h/", 200, [], [html.encode()])
    frame = page.frame_cells(160, None)
    received = through(result("frame_cells", frame))["value"]
    assert received == frame
    assert TextGrid.from_data(received).to_ansi(references=True) == (
        TextGrid.from_data(frame).to_ansi(references=True)
    )


def cells(rows=1, count=1, distinct=1, size=1, *, lengths=(1,), indices=(0,), **cell):
    """The bytes of a cell frame of one cell, with what is given changed."""
    record = {"size": 1, "flags": 0, "mask": 0, "fg": b"\0" * 3, "link": 0, **cell}
    return b"".join(
        (
            _cells.COUNTS.pack(rows, count, distinct, size),
            struct.pack(f"={len(lengths)}I", *lengths),
            struct.pack(f"={len(indices)}I", *indices),
            _cells.RECORD.pack(
                record["size"],
                record["flags"],
                record["mask"],
                record["fg"],
                b"\0" * 3,
                record["link"],
            ),
            record.get("text", b"a"),
        )
    )


def frame_of(piece):
    value = (
        '{"columns":1,"width":1,"truncated":false,"canvas":null,"links":[],'
        '"scroll_row":0,'
    )
    value += f'"total_rows":1,"rows":{{"$b":[0,{len(piece)}]}}}}'
    return answer(value, "frame_cells", piece)


def test_cell_bytes_are_checked():
    (message,) = MessageReader(FROM_ENGINE).feed(frame_of(cells()))
    assert message["value"]["rows"] == [[["a", None, None, 0, 0]]]


@pytest.mark.parametrize(
    "piece",
    [
        b"",
        cells()[:-1],
        cells() + b"x",
        cells(rows=2**32 - 1),
        cells(count=2**32 - 1),
        cells(distinct=2),
        cells(size=2**32 - 1),
        cells(lengths=(2,)),
        cells(indices=(1,)),
        cells(flags=32),
        cells(mask=4),
        cells(fg=b"abc"),
        cells(link=2**54),
        cells(size=2),
        cells(text=b"\xff"),
        cells(text=b"ab", size=2),
    ],
    ids=[f"piece{i}" for i in range(16)],
)
def test_wrong_cell_bytes_are_refused(piece):
    refused(frame_of(piece))


def test_a_frame_over_the_cell_limit_is_cut():
    row = [["a", None, None, 0, 0]] * 1000
    frame = {"rows": [row] * (_cells.MAX_CELLS // 1000 + 5), "truncated": False}
    _cells.cut(frame)
    assert len(frame["rows"]) == _cells.MAX_CELLS // 1000
    assert frame["truncated"]


def test_a_frame_of_too_many_kinds_of_cell_is_cut_not_refused():
    """Half-block pictures make nearly every cell different."""
    rows = [
        [
            ["a", list((n * 1000 + c).to_bytes(3, "big")), None, 0, 0]
            for c in range(1000)
        ]
        for n in range(_cells.MAX_DISTINCT // 1000 + 5)
    ]
    frame = {**CELLS, "rows": rows}
    del frame["images"], frame["placements"]
    _cells.cut(frame)
    assert len(frame["rows"]) == _cells.MAX_DISTINCT // 1000
    assert frame["truncated"]
    assert through(result("frame_cells", frame))["value"] == frame


@pytest.mark.parametrize("rows", [[], [[]], [[], []]])
def test_an_empty_frame_of_cells(rows):
    value = {**CELLS, "rows": rows}
    assert through(result("frame_cells", value))["value"]["rows"] == rows


MOVED = {
    **PIXELS,
    "id": 4,
    "rgba": bytes(4),
    "moved": [1, 0],
    "rects": [[1, 0, 1, 1]],
}


def test_a_moved_frame_can_be_sent():
    assert encode(FROM_ENGINE, result("frame_pixels", MOVED))


@pytest.mark.parametrize(
    "changes",
    [
        {"rects": [[2, 0, 1, 1]]},
        {"rects": [[-1, 0, 1, 1]]},
        {"rects": [[0, 0, 0, 1]]},
        {"rects": [[0, 0, 2, 1]]},
        {"rects": [[0, 0, 1, 1]] * 3, "rgba": bytes(12)},
        {"moved": [2, 0]},
        {"moved": [0, -1]},
        {"id": -1},
    ],
)
def test_a_bad_moved_frame_cannot_be_sent(changes):
    with pytest.raises(MessageError):
        encode(FROM_ENGINE, result("frame_pixels", {**MOVED, **changes}))


@pytest.mark.parametrize("key", ["moved", "rects", "id"])
def test_part_of_a_moved_frame_cannot_be_sent(key):
    value = {k: v for k, v in MOVED.items() if k != key}
    with pytest.raises(MessageError):
        encode(FROM_ENGINE, result("frame_pixels", value))


@pytest.mark.parametrize(
    "result",
    [
        {"files": [], "resources": []},
        {"files": [{"text": "ab", "refs": [[3, 0, True, ""]]}], "resources": []},
        {
            "files": [{"text": "ab", "refs": [[2, 0, True, ""], [1, 0, True, ""]]}],
            "resources": [{"url": "http://h/", "kind": "file", "file": None}],
        },
        {
            "files": [{"text": "", "refs": []}],
            "resources": [{"url": "http://h/", "kind": "sheet", "file": 1}],
        },
    ],
)
def test_a_page_to_save_that_does_not_hold_together_is_refused(result):
    with pytest.raises(MessageError):
        METHODS["describe_for_saving"].result.dec(result, None)
