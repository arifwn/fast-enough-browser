"""Generate ``src/fastenough/ui/wayland/_protocol.py`` from Wayland XML files.

Run with::

    .venv/bin/python tools/wayland_scanner.py

The output is deterministic for the same input files and matches ``ruff format``.
"""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROTOCOLS = Path(__file__).resolve().parent / "wayland-protocols"
DEFAULT_OUTPUT = ROOT / "src/fastenough/ui/wayland/_protocol.py"

VALID_ARG_TYPES = frozenset(
    {"int", "uint", "fixed", "string", "object", "new_id", "array", "fd"}
)


@dataclass(frozen=True)
class _ArgSpec:
    name: str
    type: str
    interface: str | None
    allow_null: bool
    enum: str | None


@dataclass(frozen=True)
class _MsgSpec:
    name: str
    opcode: int
    args: tuple[_ArgSpec, ...]
    since: int
    is_destructor: bool


@dataclass(frozen=True)
class _EnumEntrySpec:
    name: str
    value: int
    since: int


@dataclass(frozen=True)
class _EnumSpec:
    name: str
    bitfield: bool
    since: int
    entries: tuple[_EnumEntrySpec, ...]


@dataclass(frozen=True)
class _InterfaceSpec:
    name: str
    version: int
    requests: tuple[_MsgSpec, ...]
    events: tuple[_MsgSpec, ...]
    enums: tuple[_EnumSpec, ...]


def _parse_int(value: str | None, default: int = 1) -> int:
    if value is None:
        return default
    return int(value, 0)


def _parse_arg(elem: ET.Element) -> _ArgSpec:
    name = elem.attrib["name"]
    arg_type = elem.attrib["type"]
    if arg_type not in VALID_ARG_TYPES:
        raise ValueError(f"unknown argument type {arg_type!r} on {name!r}")
    return _ArgSpec(
        name=name,
        type=arg_type,
        interface=elem.attrib.get("interface"),
        allow_null=elem.attrib.get("allow-null") == "true",
        enum=elem.attrib.get("enum"),
    )


def _parse_message(elem: ET.Element, opcode: int) -> _MsgSpec:
    return _MsgSpec(
        name=elem.attrib["name"],
        opcode=opcode,
        args=tuple(_parse_arg(arg) for arg in elem.findall("arg")),
        since=_parse_int(elem.attrib.get("since"), 1),
        is_destructor=elem.attrib.get("type") == "destructor",
    )


def _parse_enum(elem: ET.Element) -> _EnumSpec:
    entries = tuple(
        _EnumEntrySpec(
            name=entry.attrib["name"],
            value=_parse_int(entry.attrib["value"]),
            since=_parse_int(entry.attrib.get("since"), 1),
        )
        for entry in elem.findall("entry")
    )
    return _EnumSpec(
        name=elem.attrib["name"],
        bitfield=elem.attrib.get("bitfield") == "true",
        since=_parse_int(elem.attrib.get("since"), 1),
        entries=entries,
    )


def parse_protocol_dir(protocol_dir: Path = DEFAULT_PROTOCOLS) -> list[_InterfaceSpec]:
    """Parse every ``*.xml`` protocol file in ``protocol_dir``."""
    xml_paths = sorted(protocol_dir.glob("*.xml"))
    if not xml_paths:
        raise FileNotFoundError(f"no *.xml files found in {protocol_dir}")

    seen: set[str] = set()
    interfaces: list[_InterfaceSpec] = []
    for path in xml_paths:
        root = ET.parse(path).getroot()
        for iface_elem in root.findall("interface"):
            name = iface_elem.attrib["name"]
            if name in seen:
                raise ValueError(f"duplicate interface {name!r} in {path}")
            seen.add(name)
            version = _parse_int(iface_elem.attrib["version"])
            requests = tuple(
                _parse_message(msg, opcode)
                for opcode, msg in enumerate(iface_elem.findall("request"))
            )
            events = tuple(
                _parse_message(msg, opcode)
                for opcode, msg in enumerate(iface_elem.findall("event"))
            )
            enums = tuple(_parse_enum(en) for en in iface_elem.findall("enum"))
            interfaces.append(
                _InterfaceSpec(
                    name=name,
                    version=version,
                    requests=requests,
                    events=events,
                    enums=enums,
                )
            )
    return interfaces


def _q(text: str) -> str:
    """Format a Python string literal with double quotes, matching ``ruff format``."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_call(
    indent: str, func: str, positional: list[str], keyword: list[tuple[str, str]]
) -> list[str]:
    parts = [*positional, *(f"{k}={v}" for k, v in keyword)]
    single = f"{indent}{func}({', '.join(parts)}),"
    if len(single) <= 88:
        return [single]
    lines = [f"{indent}{func}("]
    for item in parts:
        lines.append(f"{indent}    {item},")
    lines.append(f"{indent}),")
    return lines


def _format_arg(indent: str, arg: _ArgSpec) -> list[str]:
    pos = [_q(arg.name), _q(arg.type)]
    kw: list[tuple[str, str]] = []
    if arg.interface is not None:
        kw.append(("interface", _q(arg.interface)))
    if arg.allow_null:
        kw.append(("allow_null", "True"))
    if arg.enum is not None:
        kw.append(("enum", _q(arg.enum)))
    return _format_call(indent, "Arg", pos, kw)


def _format_message(indent: str, msg: _MsgSpec) -> list[str]:
    fd_count = sum(1 for a in msg.args if a.type == "fd")
    kw: list[tuple[str, str]] = []
    if msg.since != 1:
        kw.append(("since", str(msg.since)))
    if msg.is_destructor:
        kw.append(("is_destructor", "True"))
    if fd_count:
        kw.append(("fd_count", str(fd_count)))
    kw_str = "".join(f", {k}={v}" for k, v in kw)
    if not msg.args:
        single = f"{indent}Message({_q(msg.name)}, {msg.opcode}, (){kw_str}),"
        if len(single) <= 88:
            return [single]
    if len(msg.args) == 1:
        arg_lines = _format_arg("", msg.args[0])
        if len(arg_lines) == 1:
            arg_inner = arg_lines[0].rstrip(",")
            single = (
                f"{indent}Message({_q(msg.name)}, {msg.opcode}, "
                f"({arg_inner},){kw_str}),"
            )
            if len(single) <= 88:
                return [single]
    lines = [f"{indent}Message("]
    lines.append(f"{indent}    {_q(msg.name)},")
    lines.append(f"{indent}    {msg.opcode},")
    if not msg.args:
        lines.append(f"{indent}    (),")
    elif len(msg.args) == 1:
        arg_lines = _format_arg("", msg.args[0])
        if len(arg_lines) == 1:
            arg_inner = arg_lines[0].rstrip(",")
            one_tuple = f"{indent}    ({arg_inner},),"
            if len(one_tuple) <= 88:
                lines.append(one_tuple)
            else:
                lines.append(f"{indent}    (")
                lines.extend(_format_arg(indent + "        ", msg.args[0]))
                lines.append(f"{indent}    ),")
        else:
            lines.append(f"{indent}    (")
            lines.extend(_format_arg(indent + "        ", msg.args[0]))
            lines.append(f"{indent}    ),")
    else:
        lines.append(f"{indent}    (")
        for arg in msg.args:
            lines.extend(_format_arg(indent + "        ", arg))
        lines.append(f"{indent}    ),")
    for k, v in kw:
        lines.append(f"{indent}    {k}={v},")
    lines.append(f"{indent}),")
    return lines


def _format_enum(indent: str, enum: _EnumSpec) -> list[str]:
    kw_outer = []
    if enum.bitfield:
        kw_outer.append("bitfield=True")
    if enum.since != 1:
        kw_outer.append(f"since={enum.since}")
    kw_str = "".join(f", {item}" for item in kw_outer)
    if len(enum.entries) == 1:
        e = enum.entries[0]
        ekw = [("since", str(e.since))] if e.since != 1 else []
        elines = _format_call("", "EnumEntry", [_q(e.name), str(e.value)], ekw)
        if len(elines) == 1:
            e_inner = elines[0].rstrip(",")
            single = (
                f"{indent}{_q(enum.name)}: Enum({_q(enum.name)}, ({e_inner},){kw_str}),"
            )
            if len(single) <= 88:
                return [single]
    lines = [f"{indent}{_q(enum.name)}: Enum("]
    lines.append(f"{indent}    {_q(enum.name)},")
    if not enum.entries:
        lines.append(f"{indent}    (),")
    elif len(enum.entries) == 1:
        e = enum.entries[0]
        ekw = [("since", str(e.since))] if e.since != 1 else []
        elines = _format_call("", "EnumEntry", [_q(e.name), str(e.value)], ekw)
        if len(elines) == 1:
            e_inner = elines[0].rstrip(",")
            one_tuple = f"{indent}    ({e_inner},),"
            if len(one_tuple) <= 88:
                lines.append(one_tuple)
            else:
                lines.append(f"{indent}    (")
                lines.extend(
                    _format_call(
                        indent + "        ",
                        "EnumEntry",
                        [_q(e.name), str(e.value)],
                        ekw,
                    )
                )
                lines.append(f"{indent}    ),")
        else:
            lines.append(f"{indent}    (")
            lines.extend(
                _format_call(
                    indent + "        ",
                    "EnumEntry",
                    [_q(e.name), str(e.value)],
                    ekw,
                )
            )
            lines.append(f"{indent}    ),")
    else:
        lines.append(f"{indent}    (")
        for entry in enum.entries:
            kw = [("since", str(entry.since))] if entry.since != 1 else []
            lines.extend(
                _format_call(
                    indent + "        ",
                    "EnumEntry",
                    [_q(entry.name), str(entry.value)],
                    kw,
                )
            )
        lines.append(f"{indent}    ),")
    if enum.bitfield:
        lines.append(f"{indent}    bitfield=True,")
    if enum.since != 1:
        lines.append(f"{indent}    since={enum.since},")
    lines.append(f"{indent}),")
    return lines


def _format_msg_tuple(field: str, msgs: tuple[_MsgSpec, ...]) -> list[str]:
    if not msgs:
        return [f"        {field}=(),"]
    if len(msgs) == 1:
        single_lines = _format_message("", msgs[0])
        if len(single_lines) == 1:
            inner = single_lines[0].rstrip(",")
            one_line = f"        {field}=({inner},),"
            if len(one_line) <= 88:
                return [one_line]
    lines = [f"        {field}=("]
    for msg in msgs:
        lines.extend(_format_message("            ", msg))
    lines.append("        ),")
    return lines


def _format_interface(iface: _InterfaceSpec) -> list[str]:
    lines = [f"    {_q(iface.name)}: Interface("]
    lines.append(f"        {_q(iface.name)},")
    lines.append(f"        {iface.version},")
    lines.extend(_format_msg_tuple("requests", iface.requests))
    lines.extend(_format_msg_tuple("events", iface.events))
    if iface.enums:
        lines.append("        enums={")
        for en in iface.enums:
            lines.extend(_format_enum("            ", en))
        lines.append("        },")
    else:
        lines.append("        enums={},")
    lines.append("    ),")
    return lines


_HEADER = '''"""Wayland protocol interface, message and enum tables.

Generated from ``tools/wayland-protocols/*.xml`` by ``tools/wayland_scanner.py``.
Do not edit by hand; rerun the scanner after changing any protocol XML.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "INTERFACES",
    "Arg",
    "Enum",
    "EnumEntry",
    "Interface",
    "Message",
]


@dataclass(frozen=True, slots=True)
class Arg:
    name: str
    type: str
    interface: str | None = None
    allow_null: bool = False
    enum: str | None = None


@dataclass(frozen=True, slots=True)
class Message:
    name: str
    opcode: int
    args: tuple[Arg, ...]
    since: int = 1
    is_destructor: bool = False
    fd_count: int = 0


@dataclass(frozen=True, slots=True)
class EnumEntry:
    name: str
    value: int
    since: int = 1


@dataclass(frozen=True, slots=True)
class Enum:
    name: str
    entries: tuple[EnumEntry, ...]
    bitfield: bool = False
    since: int = 1

    def __getitem__(self, name: str) -> int:
        for entry in self.entries:
            if entry.name == name:
                return entry.value
        raise KeyError(name)

    def get(self, name: str, default: int | None = None) -> int | None:
        for entry in self.entries:
            if entry.name == name:
                return entry.value
        return default


@dataclass(frozen=True, slots=True)
class Interface:
    name: str
    version: int
    requests: tuple[Message, ...]
    events: tuple[Message, ...]
    enums: dict[str, Enum]

    def request(self, name: str) -> Message:
        for msg in self.requests:
            if msg.name == name:
                return msg
        raise KeyError(f"{self.name} has no request {name!r}")

    def event(self, name: str) -> Message:
        for msg in self.events:
            if msg.name == name:
                return msg
        raise KeyError(f"{self.name} has no event {name!r}")

    def enum(self, name: str) -> Enum:
        return self.enums[name]


INTERFACES: dict[str, Interface] = {
'''


def build(protocol_dir: Path = DEFAULT_PROTOCOLS) -> str:
    """Return the generated ``_protocol.py`` source text."""
    interfaces = parse_protocol_dir(protocol_dir)
    lines = [_HEADER.rstrip("\n")]
    for iface in interfaces:
        lines.extend(_format_interface(iface))
    lines.append("}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--protocols",
        type=Path,
        default=DEFAULT_PROTOCOLS,
        help="directory of Wayland protocol XML files",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="output Python module path",
    )
    args = parser.parse_args(argv)
    source = build(args.protocols)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(source, encoding="utf-8")
    print(f"wrote {args.output} ({len(source)} bytes)")


if __name__ == "__main__":
    main()
