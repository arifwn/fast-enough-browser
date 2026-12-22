"""The derived state pseudo-classes on dom trees, and the hook that overrides them.

The defaults come from the HTML Standard's rules (ADR 0014): interaction
state needs the host's hook and is false here, while :defined, :open and the
form pseudo-classes derive from attributes and the ancestor chain.
"""

import pytest

from fastenough import css
from fastenough.css import selectors
from fastenough.dom import parse

# The 22 input type states, and the ones each attribute applies to (the HTML
# input summary table).
INPUT_TYPES = [
    "hidden",
    "text",
    "search",
    "tel",
    "url",
    "email",
    "password",
    "date",
    "month",
    "week",
    "time",
    "datetime-local",
    "number",
    "range",
    "color",
    "checkbox",
    "radio",
    "file",
    "submit",
    "image",
    "reset",
    "button",
]
REQUIRED_APPLIES = {
    "text",
    "search",
    "url",
    "tel",
    "email",
    "password",
    "date",
    "month",
    "week",
    "time",
    "datetime-local",
    "number",
    "checkbox",
    "radio",
    "file",
}
READONLY_APPLIES = {
    "text",
    "search",
    "url",
    "tel",
    "email",
    "password",
    "date",
    "month",
    "week",
    "time",
    "datetime-local",
    "number",
}
PLACEHOLDER_APPLIES = {
    "text",
    "search",
    "url",
    "tel",
    "email",
    "password",
    "number",
}


def _selected(html, selector):
    """The ``data-t`` markers of the elements matching ``selector``."""
    document = parse(f"<html><body>{html}</body></html>")

    return [
        element.get_attribute("data-t")
        for element in selectors.compile(selector).select(document)
    ]


def _matches(html, selector):
    """Whether the snippet's first element matches ``selector``."""
    document = parse(f"<html><body>{html}</body></html>")
    (element,) = document.query_selector("body").children

    return selectors.compile(selector).matches(element)


# Attribute applicability per input type.


def _all_types(attributes):
    return "".join(
        f'<input type="{name}" {attributes} data-t="{name}">' for name in INPUT_TYPES
    )


@pytest.mark.parametrize(
    ("attributes", "selector", "expected"),
    [
        ("required", ":required", REQUIRED_APPLIES),
        ("required", ":optional", set()),
        ("", ":required", set()),
        ("", ":optional", REQUIRED_APPLIES),
        ("", ":read-write", READONLY_APPLIES),
        ("readonly", ":read-write", set()),
        ("disabled", ":read-write", set()),
        ('placeholder="ph"', ":placeholder-shown", PLACEHOLDER_APPLIES),
        ('placeholder="ph" value=""', ":placeholder-shown", PLACEHOLDER_APPLIES),
        ('placeholder="ph" value="x"', ":placeholder-shown", set()),
    ],
)
def test_input_type_applicability(attributes, selector, expected):
    assert set(_selected(_all_types(attributes), selector)) == expected


def test_every_input_type_matches_read_only_when_not_read_write():
    html = _all_types("")

    assert set(_selected(html, "input:read-only")) == set(INPUT_TYPES) - (
        READONLY_APPLIES
    )
    # With readonly, the applicable types also match :read-only.
    html = _all_types("readonly")

    assert set(_selected(html, "input:read-only")) == set(INPUT_TYPES)


def test_a_non_control_input_attribute_is_ignored():
    html = '<input type="submit" required readonly placeholder="p" data-t="s">'

    assert _selected(html, ":required") == []
    assert _selected(html, ":optional") == []
    assert _selected(html, ":placeholder-shown") == []
    assert _selected(html, ":read-write") == []
    assert _selected(html, "body :read-only") == ["s"]


# :disabled and :enabled.


@pytest.mark.parametrize(
    "control", ["button", "input", "select", "textarea", "fieldset"]
)
def test_each_control_kind_is_disabled_by_its_own_attribute(control):
    assert _matches(f"<{control} disabled>", f"{control}:disabled") is True
    assert _matches(f"<{control}>", f"{control}:disabled") is False


@pytest.mark.parametrize(
    "control", ["button", "input", "select", "textarea", "optgroup", "option"]
)
def test_each_enabled_kind(control):
    assert _matches(f"<{control}>", f"{control}:enabled") is True


def test_a_div_is_never_enabled_or_disabled():
    assert _matches("<div>", ":enabled") is False
    assert _matches("<div disabled>", ":disabled") is False


def test_a_disabled_fieldset_disables_its_descendants():
    html = (
        "<fieldset disabled data-t=f><fieldset data-t=g>"
        "<input data-t=i><textarea data-t=t></textarea></fieldset></fieldset>"
    )

    assert _selected(html, ":disabled") == ["f", "g", "i", "t"]


def test_the_first_legend_element_child_is_exempt():
    html = (
        "<fieldset disabled data-t=f>"
        "<legend data-t=l><input data-t=a><input data-t=b></input></legend>"
        "<legend data-t=m><input data-t=c></legend>"
        "<input data-t=d>"
        "</fieldset>"
    )

    assert _selected(html, ":disabled") == ["f", "c", "d"]


def test_a_legend_that_is_not_a_direct_child_gives_no_exemption():
    html = (
        "<fieldset disabled data-t=f><div><legend><input data-t=a></legend></div>"
        "</fieldset>"
    )

    assert _selected(html, ":disabled") == ["f", "a"]


def test_nested_disabled_fieldsets():
    html = (
        "<fieldset data-t=outer><fieldset disabled data-t=middle><legend></legend>"
        "<fieldset data-t=inner><input data-t=i></fieldset></fieldset></fieldset>"
    )

    assert _selected(html, ":disabled") == ["middle", "inner", "i"]


def test_a_disabled_select_disables_its_optgroup_and_options():
    html = "<select disabled data-t=s><optgroup data-t=g><option data-t=o>"

    assert _selected(html, ":disabled") == ["s", "g", "o"]


def test_a_disabled_optgroup_disables_its_own_options():
    html = "<select data-t=s><optgroup disabled data-t=g><option data-t=o>"

    assert _selected(html, ":disabled") == ["g", "o"]
    assert _selected(html, ":enabled") == ["s"]


def test_the_option_disabled_walk_stops_at_boundaries():
    """concept-option-disabled stops at hr and datalist, not just select.

    The ``hr`` case is built with the dom API because the parser never puts
    children inside a void element.
    """
    document = parse("<html><body></body></html>")
    body = document.query_selector("body")
    optgroup = document.create_element("optgroup")
    optgroup.set_attribute("disabled", "")
    body.append(optgroup)
    for boundary_name in ("hr", "datalist"):
        boundary = document.create_element(boundary_name)
        option = document.create_element("option")
        option.set_attribute("data-t", boundary_name)
        boundary.append(option)
        optgroup.append(boundary)
    direct = document.create_element("option")
    optgroup.append(direct)

    selector = selectors.compile("option:disabled")

    assert [node.get_attribute("data-t") for node in selector.select(document)] == [
        None  # the direct option, which has no marker
    ]
    assert selector.matches(direct) is True
    for boundary_name in ("hr", "datalist"):
        boundary = body.query_selector(boundary_name)
        assert selector.matches(boundary.element_children().__next__()) is False


def test_an_option_is_disabled_by_the_concept_steps_or_a_disabled_select():
    html = (
        "<select data-t=s><option data-t=plain><option disabled data-t=own>"
        "<optgroup disabled><option data-t=via-group></select>"
        "<datalist><option data-t=in-list></datalist>"
    )

    assert _selected(html, "option:disabled") == ["own", "via-group"]


# :checked and :default.


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ('<input type="checkbox" checked>', True),
        ('<input type="radio" checked>', True),
        ('<input type="checkbox">', False),
        ('<input type="text" checked>', False),
        ("<select><option selected>", True),
        ("<option selected>", True),
        ("<option>", False),
        ("<button>", False),
    ],
)
@pytest.mark.parametrize("selector", [":checked", ":default"])
def test_checked_and_default(html, selector, expected):
    document = parse(f"<html><body>{html}</body></html>")
    element = document.query_selector("option, input[type], button")

    assert selectors.compile(selector).matches(element) is expected


# :required and :optional outside the input table.


def test_select_and_textarea_required():
    assert _matches("<select required>", ":required") is True
    assert _matches("<textarea required></textarea>", ":required") is True
    assert _matches("<select>", ":optional") is True
    assert _matches("<textarea></textarea>", ":optional") is True
    assert _matches("<div required>", ":required") is False


# :read-write, :read-only and contenteditable.


@pytest.mark.parametrize(
    ("value", "editable"),
    [
        ("", True),  # the empty value is the true state
        ("true", True),
        ("TRUE", True),  # ASCII case-insensitive
        ("plaintext-only", True),
        ("false", False),
        ("bogus", None),  # unknown: inherit
    ],
)
def test_contenteditable_states(value, editable):
    html = f'<div contenteditable="{value}"><div><p data-t=x>'

    # None means inherit, and nothing above the div is editable.
    expected = bool(editable)
    assert (_selected(html, "p:read-write") == ["x"]) is expected
    assert (_selected(html, "p:read-only") == ["x"]) is not expected


def test_the_editing_host_and_its_descendants_are_read_write():
    html = '<div contenteditable="true" data-t=host><div data-t=mid><p data-t=p>'

    assert _selected(html, "body :read-write") == ["host", "mid", "p"]
    assert _selected(html, "body :read-only") == []


def test_contenteditable_inherits_through_several_levels():
    html = (
        "<div contenteditable data-t=host><div data-t=two><div data-t=three>"
        "<p data-t=deep>"
        '<span contenteditable="false" data-t=off><b data-t=island>'
    )

    assert _selected(html, "body :read-write") == ["host", "two", "three", "deep"]
    assert _selected(html, "body :read-only") == ["off", "island"]


def test_an_unknown_contenteditable_value_inherits_the_parent_state():
    html = (
        '<div contenteditable="bogus" data-t=a>'
        '<div contenteditable="true" data-t=host><p data-t=b>'
        "</div>"
        "<div data-t=c><p data-t=d>"
        "</div>"
    )

    assert _selected(html, "body :read-write") == ["host", "b"]
    assert _selected(html, "body :read-only") == ["a", "c", "d"]


def test_foreign_elements_match_neither_read_state():
    html = "<svg data-t=s></svg>"

    assert _selected(html, "body :read-write") == []
    assert _selected(html, "body :read-only") == []


def test_a_plain_html_element_is_read_only():
    assert _matches("<p>", ":read-only") is True


# :placeholder-shown.


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ('<textarea placeholder="p"></textarea>', True),
        ('<textarea placeholder="p">x</textarea>', False),
        ("<textarea></textarea>", False),
        ('<input placeholder="p" value="x">', False),
        ('<input type="submit" placeholder="p">', False),
    ],
)
def test_placeholder_shown(html, expected):
    assert _matches(html, ":placeholder-shown") is expected


def test_a_textarea_is_read_write_and_shows_no_placeholder_with_text():
    html = '<textarea placeholder="p" data-t=t>text</textarea>'

    assert _selected(html, "textarea:read-write") == ["t"]
    assert _selected(html, "textarea:placeholder-shown") == []


# The hook overrides every derived default, in both directions.


class HookedElement:
    """A minimal element whose ``pseudo_class_state`` answers from a dict."""

    def __init__(self, local_name, attributes=None):
        self.local_name = local_name
        self.attributes = dict(attributes or {})
        self.parent_element = None
        self.states = {}

    def get_attribute(self, name):
        return self.attributes.get(name)

    def element_children(self):
        return iter(())

    @property
    def previous_element_sibling(self):
        return None

    @property
    def next_element_sibling(self):
        return None

    def pseudo_class_state(self, name):
        return self.states.get(name)


HOOK_DERIVED_STATES = [
    ("defined", ("div", {}), ("my-element", {})),
    ("open", ("details", {"open": ""}), ("details", {})),
    ("disabled", ("input", {"disabled": ""}), ("input", {})),
    ("enabled", ("input", {}), ("input", {"disabled": ""})),
    (
        "checked",
        ("input", {"type": "checkbox", "checked": ""}),
        ("input", {"type": "checkbox"}),
    ),
    (
        "default",
        ("input", {"type": "radio", "checked": ""}),
        ("input", {"type": "radio"}),
    ),
    ("required", ("input", {"required": ""}), ("input", {})),
    ("optional", ("input", {}), ("input", {"required": ""})),
    ("read-write", ("div", {"contenteditable": ""}), ("div", {})),
    ("read-only", ("div", {}), ("div", {"contenteditable": "true"})),
    (
        "placeholder-shown",
        ("input", {"placeholder": "p"}),
        ("input", {"placeholder": "p", "value": "x"}),
    ),
]


@pytest.mark.parametrize(("name", "tree_true", "tree_false"), HOOK_DERIVED_STATES)
def test_the_hook_overrides_each_derived_default(name, tree_true, tree_false):
    selector = selectors.compile(f":{name}")

    for (local_name, attributes), default in (tree_true, True), (tree_false, False):
        element = HookedElement(local_name, attributes)
        assert selector.matches(element) is default
        for answer in (True, False):
            hooked = HookedElement(local_name, attributes)
            hooked.states[name] = answer
            assert selector.matches(hooked) is answer


# The cascade.


def test_a_disabled_input_rule_applies_through_the_cascade():
    document = parse("<html><body><input disabled><input></body></html>")
    resolver = css.StyleResolver(
        author=css.parse_stylesheet("input:disabled { color: red }")
    )
    disabled, plain = document.query_selector_all("input")
    red = css.properties.parse_declaration("color", "red")["color"]

    assert resolver.computed_style(disabled)["color"] == red
    assert resolver.computed_style(plain)["color"] != red


def test_the_user_agent_sheet_keeps_every_form_pseudo_class_rule():
    """html.css uses ``:disabled`` (renderer step 6c-2), which must compile."""

    sheet = css.default_stylesheet()

    # The five pseudo-element rules compile since step 8a, so nothing is
    # dropped; an unknown form pseudo-class would raise and show up here.
    assert sheet.dropped_rules == 0
    assert len(list(sheet.style_rules())) == 190
