"""Shared helpers for the html5lib-tests tree-construction runner.

The test module and ``tools/update_html5lib_expected_failures.py`` both load this
file by path with ``importlib.util``, because pytest runs with
``--import-mode=importlib`` and ``tests/`` has no ``__init__.py`` files.
"""

from dataclasses import dataclass
from pathlib import Path

from fastenough import dom

TREE_CONSTRUCTION_DIR = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "html5lib-tests"
    / "tree-construction"
)

_MARKERS = frozenset(
    {
        "#errors",
        "#new-errors",
        "#document-fragment",
        "#script-on",
        "#script-off",
        "#document",
    }
)

# html5lib-tests prints foreign elements as "<prefix local-name>" and namespaced
# attributes as "prefix local-name=...".
_ELEMENT_PREFIXES = {
    dom.SVG_NAMESPACE: "svg",
    dom.MATHML_NAMESPACE: "math",
}
_ATTRIBUTE_PREFIXES = {
    dom.XLINK_NAMESPACE: "xlink",
    dom.XML_NAMESPACE: "xml",
    dom.XMLNS_NAMESPACE: "xmlns",
}


class UnsupportedCaseError(Exception):
    """Raised for a case the harness cannot express, such as a foreign fragment context."""


@dataclass(frozen=True)
class Case:
    """One tree-construction case from a ``.dat`` file."""

    id: str
    data: str
    expected: str
    fragment_context: str | None = None
    scripting: str | None = None
    file: str = ""


def discover_cases(root=TREE_CONSTRUCTION_DIR):
    """Return every case under ``root``, ordered by file name and file position."""
    root = Path(root)
    cases = []
    for path in sorted(root.rglob("*.dat")):
        relative = path.relative_to(root).with_suffix("").as_posix()
        stem = relative.replace("/", "-")
        text = path.read_text(encoding="utf-8")
        cases.extend(parse_dat(text, stem, file=relative))
    return cases


def parse_dat(text, stem, file=""):
    """Parse one ``.dat`` file into a list of :class:`Case` objects."""
    lines = text.split("\n")
    starts = [index for index, line in enumerate(lines) if line == "#data"]
    cases = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        cases.append(_parse_case(lines[start + 1 : end], f"{stem}-{position}", file))
    return cases


def _parse_case(lines, case_id, file):
    try:
        errors_index = lines.index("#errors")
    except ValueError as exc:
        raise ValueError(f"{case_id}: missing #errors section") from exc

    data = "\n".join(lines[:errors_index])
    index = errors_index + 1
    fragment_context = None
    scripting = None
    expected = None

    while index < len(lines):
        marker = lines[index]
        if marker == "#new-errors":
            index += 1
            while index < len(lines) and lines[index] not in _MARKERS:
                index += 1
        elif marker == "#document-fragment":
            if index + 1 >= len(lines):
                raise ValueError(f"{case_id}: missing fragment context")
            fragment_context = lines[index + 1]
            index += 2
        elif marker in ("#script-on", "#script-off"):
            scripting = marker.removeprefix("#script-")
            index += 1
        elif marker == "#document":
            expected_lines = lines[index + 1 :]
            while expected_lines and expected_lines[-1] == "":
                expected_lines.pop()
            expected = "\n".join(expected_lines)
            break
        else:
            # #errors lines are ignored, and unknown lines before #document do
            # not carry information we use.
            index += 1

    if expected is None:
        raise ValueError(f"{case_id}: missing #document section")

    return Case(
        id=case_id,
        data=data,
        expected=expected,
        fragment_context=fragment_context,
        scripting=scripting,
        file=file,
    )


def is_foreign_context(fragment_context):
    """Whether a fragment context starts with an SVG or MathML namespace prefix."""
    return fragment_context is not None and fragment_context.startswith(
        ("svg ", "math ")
    )


def parse_and_dump(case):
    """Parse ``case`` with the public ``dom`` API and return the upstream tree dump."""
    if case.fragment_context is None and case.scripting == "on":
        parser = dom.Parser(scripting=True)
        parser.feed(case.data)
        parser.close()
        root = parser.document
    elif case.fragment_context is None:
        root = dom.parse(case.data)
    elif is_foreign_context(case.fragment_context):
        prefix, _, name = case.fragment_context.partition(" ")
        namespace_uri = dom.SVG_NAMESPACE if prefix == "svg" else dom.MATHML_NAMESPACE
        context = dom.Document().create_element_ns(namespace_uri, name)
        root = dom.parse_fragment(case.data, context=context)
    else:
        root = dom.parse_fragment(case.data, context=case.fragment_context)
    return dump_tree(root)


def dump_tree(root):
    """Dump a Document or DocumentFragment in the html5lib tree-construction format."""
    lines = []
    if isinstance(root, (dom.Document, dom.DocumentFragment)):
        for child in root.child_nodes:
            _dump_node(child, 0, lines)
    else:
        _dump_node(root, 0, lines)
    return "\n".join(lines)


def _dump_node(node, depth, lines):
    prefix = "| " + "  " * depth
    if isinstance(node, dom.Element):
        element_prefix = _ELEMENT_PREFIXES.get(node.namespace_uri)
        name = node.local_name
        if element_prefix is not None:
            name = f"{element_prefix} {name}"
        lines.append(f"{prefix}<{name}>")
        attribute_prefix = "| " + "  " * (depth + 1)
        attributes = []
        for name, value in node.attributes.items():
            namespace_uri = node.attribute_namespace_uri(name)
            attribute_element_prefix = _ATTRIBUTE_PREFIXES.get(namespace_uri)
            if attribute_element_prefix is not None:
                local_name = name.rpartition(":")[2]
                name = f"{attribute_element_prefix} {local_name}"
            attributes.append(f'{attribute_prefix}{name}="{value}"')
        lines.extend(sorted(attributes))
        if isinstance(node, dom.TemplateElement):
            # html5lib-tests prints template contents as a "content" line one
            # level deeper, followed by the contents' children.
            content_prefix = "| " + "  " * (depth + 1)
            lines.append(f"{content_prefix}content")
            for child in node.content.child_nodes:
                _dump_node(child, depth + 2, lines)
        else:
            for child in node.child_nodes:
                _dump_node(child, depth + 1, lines)
    elif isinstance(node, dom.Text):
        lines.append(f'{prefix}"{node.data}"')
    elif isinstance(node, dom.Comment):
        lines.append(f"{prefix}<!-- {node.data} -->")
    elif isinstance(node, dom.DocumentType):
        line = f"{prefix}<!DOCTYPE {node.name}"
        if node.public_id or node.system_id:
            line += f' "{node.public_id}" "{node.system_id}"'
        lines.append(line + ">")
    else:
        raise TypeError(f"cannot dump node of type {type(node).__name__}")
