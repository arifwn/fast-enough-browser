"""Form validity pseudo-classes (:valid, :invalid, :in-range, :out-of-range, :user-*)."""

from __future__ import annotations

import pytest

from fastenough import dom
from fastenough.css import selectors, supports


def _matches_all(html: str, selector: str) -> list[str]:
    document = dom.parse(f"<!DOCTYPE html><html><body>{html}</body></html>")
    return [
        el.get_attribute("id")
        for el in selectors.compile(selector).select(document)
        if el.get_attribute("id")
    ]


def _states(html: str, target_id: str = "t") -> tuple[bool, bool, bool, bool]:
    document = dom.parse(f"<!DOCTYPE html><html><body>{html}</body></html>")
    el = document.query_selector(f"#{target_id}")
    cache = {}
    return (
        selectors.compile(":valid").matches(el, cache),
        selectors.compile(":invalid").matches(el, cache),
        selectors.compile(":in-range").matches(el, cache),
        selectors.compile(":out-of-range").matches(el, cache),
    )


# -- Parsing, specificity, @supports, compound pseudo-classes ------------------


@pytest.mark.parametrize(
    ("pseudo", "is_count", "has_count", "not_count"),
    [
        (":valid", 0, 0, 1),
        (":invalid", 2, 1, 0),
        (":in-range", 0, 0, 1),
        (":out-of-range", 0, 0, 1),
        (":user-valid", 0, 0, 1),
        (":user-invalid", 0, 0, 1),
    ],
)
def test_validity_pseudo_classes_parse_and_work_in_logical_selectors(
    pseudo, is_count, has_count, not_count
):
    assert supports.supports(f"selector(input{pseudo})") is True
    assert selectors.compile(pseudo).selectors[0].specificity == (0, 1, 0)
    doc = dom.parse("<!DOCTYPE html><form><input id=a required></form>")
    assert len(doc.query_selector_all(f":is({pseudo})")) == is_count
    assert len(doc.query_selector_all(f"form:has({pseudo})")) == has_count
    assert len(doc.query_selector_all(f"input:not({pseudo})")) == not_count


def test_user_valid_and_user_invalid_default_false_and_obey_hook():
    class _HookEl:
        def __init__(self, states):
            self.local_name = "input"
            self.parent_element = None
            self.previous_element_sibling = None
            self.next_element_sibling = None
            self._states = states

        def get_attribute(self, name):
            return None

        def element_children(self):
            return iter(())

        def pseudo_class_state(self, name):
            return self._states.get(name)

    doc = dom.parse("<!DOCTYPE html><input id=t required><input id=u value=ok>")
    for eid in ("t", "u"):
        el = doc.query_selector(f"#{eid}")
        assert selectors.compile(":user-valid").matches(el) is False
        assert selectors.compile(":user-invalid").matches(el) is False

    hooked = _HookEl({"user-valid": True, "user-invalid": False})
    assert selectors.compile(":user-valid").matches(hooked) is True
    assert selectors.compile(":user-invalid").matches(hooked) is False


# -- Barred elements -----------------------------------------------------------


@pytest.mark.parametrize(
    "html",
    [
        "<input id=t type=hidden required>",
        "<input id=t type=reset required>",
        "<input id=t type=button required>",
        "<input id=t type=image required>",
        "<button id=t type=reset>R</button>",
        "<button id=t type=button>B</button>",
        "<input id=t type=text disabled required>",
        "<input id=t type=text readonly required>",
        "<input id=t type=number disabled>",
        "<input id=t type=number min=1 max=10 value=5 disabled>",
        "<input id=t type=number readonly>",
        "<input id=t type=number min=1 max=10 value=5 readonly>",
        "<input id=t type=range disabled>",
        "<input id=t type=range readonly>",
        "<input id=t type=hidden min=1 max=10 value=5>",
        # HTML §4.10.5.3.3: readonly bars input even when readonly does not apply.
        "<input id=t type=checkbox readonly required>",
        "<textarea id=t readonly required></textarea>",
        "<datalist><input id=t type=text required></datalist>",
        "<fieldset disabled><input id=t type=text required></fieldset>",
        "<output id=t>x</output>",
        "<object id=t></object>",
        "<p id=t></p>",
    ],
)
def test_barred_and_non_candidate_elements_match_neither_valid_nor_invalid(html):
    assert _states(html) == (False, False, False, False)


def test_select_with_readonly_attribute_is_not_barred():
    # readonly does not apply to <select> and does not bar it (Chrome 158).
    assert _states(
        "<select id=t readonly required><option value=''>p</option><option value=1>1</option></select>"
    ) == (False, True, False, False)


def test_input_inside_first_legend_of_disabled_fieldset_is_not_barred():
    html = "<fieldset disabled><legend><input id=t required></legend></fieldset>"
    assert _states(html) == (False, True, False, False)


# -- Every input type ----------------------------------------------------------


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        # text / search / tel / password
        ("<input id=t type=text required>", (False, True, False, False)),
        ("<input id=t type=text required value='ok'>", (True, False, False, False)),
        ("<input id=t type=text required value='\n\r'>", (False, True, False, False)),
        ("<input id=t type=search required>", (False, True, False, False)),
        ("<input id=t type=tel required value='555'>", (True, False, False, False)),
        ("<input id=t type=password required>", (False, True, False, False)),
        # pattern is not run for safety; control satisfies it.
        (
            "<input id=t type=text pattern='[0-9]+' value='abc'>",
            (True, False, False, False),
        ),
        # minlength/maxlength do not apply without user edits.
        ("<input id=t type=text minlength=5 value='a'>", (True, False, False, False)),
        # submit / color / file / checkbox
        ("<input id=t type=submit>", (True, False, False, False)),
        ("<button id=t>Submit</button>", (True, False, False, False)),
        ("<input id=t type=color value='notacolor'>", (True, False, False, False)),
        ("<input id=t type=file required>", (False, True, False, False)),
        ("<input id=t type=file>", (True, False, False, False)),
        ("<input id=t type=checkbox required>", (False, True, False, False)),
        ("<input id=t type=checkbox required checked>", (True, False, False, False)),
        # url
        (
            "<input id=t type=url value=' https://example.com/a?b=1#c '>",
            (True, False, False, False),
        ),
        ("<input id=t type=url value='/relative'>", (False, True, False, False)),
        ("<input id=t type=url value='http://'>", (False, True, False, False)),
        (
            "<input id=t type=url value='http://[::1]:8080/'>",
            (True, False, False, False),
        ),
        (
            "<input id=t type=url value='http://example.com:99999'>",
            (False, True, False, False),
        ),
        ("<input id=t type=url required value='   '>", (False, True, False, False)),
        # email
        (
            "<input id=t type=email value=' user@example.com '>",
            (True, False, False, False),
        ),
        ("<input id=t type=email value='a@b..c'>", (False, True, False, False)),
        ("<input id=t type=email value='a@-b.com'>", (False, True, False, False)),
        (
            "<input id=t type=email multiple value='a@b.c, d@e.f'>",
            (True, False, False, False),
        ),
        (
            "<input id=t type=email multiple value='a@b.c, '>",
            (False, True, False, False),
        ),
        ("<input id=t type=email multiple value='   '>", (True, False, False, False)),
        (
            "<input id=t type=email multiple required value='   '>",
            (False, True, False, False),
        ),
        # number (Chrome 158 matches :in-range on number/temporal inputs when
        # sanitized value is empty even without min/max, measured 2026-12)
        ("<input id=t type=number value='abc' required>", (False, True, True, False)),
        ("<input id=t type=number value='1.' required>", (False, True, True, False)),
        ("<input id=t type=number min=1 max=10 value=5>", (True, False, True, False)),
        ("<input id=t type=number min=1 max=10 value=0>", (False, True, False, True)),
        ("<input id=t type=number min=1 max=10 value=11>", (False, True, False, True)),
        (
            "<input id=t type=number min=0.1 step=0.1 value=0.3>",
            (True, False, True, False),
        ),
        (
            "<input id=t type=number min=0 step=0.3 value=0.8>",
            (False, True, True, False),
        ),
        (
            "<input id=t type=number min=0 step=any value=0.123>",
            (True, False, True, False),
        ),
        # range always clamps & snaps
        ("<input id=t type=range value=200>", (True, False, True, False)),
        ("<input id=t type=range min=10 max=5 value=7>", (True, False, True, False)),
        # date / month / week / time / datetime-local
        (
            "<input id=t type=date value='2100-02-29' required>",
            (False, True, True, False),
        ),
        (
            "<input id=t type=date min='2020-01-01' max='2020-01-10' value='2020-01-05'>",
            (True, False, True, False),
        ),
        (
            "<input id=t type=date min='2020-01-01' step=2 value='2020-01-02'>",
            (False, True, True, False),
        ),
        (
            "<input id=t type=month min='2020-01' max='2020-06' value='2020-07'>",
            (False, True, False, True),
        ),
        (
            "<input id=t type=week value='2020-W53' required>",
            (True, False, False, False),
        ),
        (
            "<input id=t type=week value='2021-W53' required>",
            (False, True, True, False),
        ),
        (
            "<input id=t type=time min='21:00' max='06:00' value='23:00'>",
            (True, False, True, False),
        ),
        (
            "<input id=t type=time min='21:00' max='06:00' value='12:00'>",
            (False, True, False, True),
        ),
        (
            "<input id=t type=datetime-local value='2020-01-01 12:00' required>",
            (True, False, False, False),
        ),
        (
            "<input id=t type=datetime-local value='2020-01-01t12:00' required>",
            (False, True, True, False),
        ),
        # Chrome 158 :in-range behavior on number/temporal without min/max:
        # empty/invalid sanitized values are :in-range (even with bad min/max,
        # bad/mismatched step, or required); valid non-empty values without a
        # usable min/max are not :in-range; non-range controls match neither.
        ("<input id=t type=number>", (True, False, True, False)),
        ("<input id=t type=date>", (True, False, True, False)),
        ("<input id=t type=month>", (True, False, True, False)),
        ("<input id=t type=time value=''>", (True, False, True, False)),
        ("<input id=t type=week>", (True, False, True, False)),
        ("<input id=t type=datetime-local>", (True, False, True, False)),
        ("<input id=t type=datetime-local value='bad'>", (True, False, True, False)),
        (
            "<input id=t type=date value='2024-1-01' step='60'>",
            (True, False, True, False),
        ),
        ("<input id=t type=number value=' 7'>", (True, False, True, False)),
        ("<input id=t type=number max='abc' step='1'>", (True, False, True, False)),
        ("<input id=t required type=date>", (False, True, True, False)),
        (
            "<input id=t required type=week value='bad' step='0.5'>",
            (False, True, True, False),
        ),
        (
            "<input id=t type=number min='1' step='abc' value='5'>",
            (True, False, True, False),
        ),
        ("<input id=t type=number value='5'>", (True, False, False, False)),
        (
            "<input id=t type=number min='abc' max='def' value='5'>",
            (True, False, False, False),
        ),
        ("<input id=t type=number step='abc' value='5'>", (True, False, False, False)),
        ("<input id=t type=number step='2' value='1'>", (True, False, False, False)),
        (
            "<select id=t><option value=1>1</option></select>",
            (True, False, False, False),
        ),
        ("<textarea id=t></textarea>", (True, False, False, False)),
        ("<input id=t type=text>", (True, False, False, False)),
        ("<input id=t type=email>", (True, False, False, False)),
        ("<input id=t type=url>", (True, False, False, False)),
        ("<input id=t type=checkbox>", (True, False, False, False)),
    ],
)
def test_input_types_validity(html, expected):
    assert _states(html) == expected


# -- Radio groups, selects, forms, fieldsets, hooks ----------------------------


def test_radio_group_validity_across_forms():
    html = (
        "<form id=f1>"
        "<input id=a type=radio name=g required disabled>"
        "<input id=b type=radio name=g>"
        "<input id=c type=radio name=h required>"
        "<input id=d type=radio name=h form=f2 checked>"
        "<input id=e type=radio required>"  # unnamed radio has no group -> valid
        "</form><form id=f2><input id=f type=radio name=h></form>"
    )
    assert _states(html, "a") == (False, False, False, False)
    assert _states(html, "b") == (False, True, False, False)
    assert _states(html, "c") == (False, True, False, False)
    assert _states(html, "d") == (True, False, False, False)
    assert _states(html, "e") == (True, False, False, False)
    # In f2, h has no required radio and d is checked -> valid.
    assert _states(html, "f") == (True, False, False, False)


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        (
            "<select id=t required><option value=''>Pick</option><option value=1>One</option></select>",
            (False, True, False, False),
        ),
        (
            "<select id=t required><option>   </option><option value=1>One</option></select>",
            (False, True, False, False),
        ),
        (
            "<select id=t required><option>Pick</option><option value=1>One</option></select>",
            (True, False, False, False),
        ),
        (
            "<select id=t required><optgroup label=g><option value=''>Pick</option></optgroup></select>",
            (True, False, False, False),
        ),
        (
            "<select id=t required multiple><option value=''>Pick</option></select>",
            (False, True, False, False),
        ),
        (
            "<select id=t required size=2><option value=''>Pick</option><option value=1>One</option></select>",
            (False, True, False, False),
        ),
        (
            "<select id=t required size=2><option value=1 selected>One</option></select>",
            (True, False, False, False),
        ),
    ],
)
def test_select_validity(html, expected):
    assert _states(html) == expected


def test_forms_and_fieldsets_reflect_owned_and_descendant_controls():
    html = (
        "<form id=f1>"
        "<fieldset id=fs1><fieldset id=fs2><input id=i1 required></fieldset></fieldset>"
        "<fieldset id=fs3><input id=i2 value=ok></fieldset>"
        "<fieldset id=fs4 disabled><input id=i3 required></fieldset>"
        "</form>"
        "<form id=f2><input id=i4 form=f1 value=ok></form>"
        "<form id=f3></form>"
        "<input id=i5 form=f3 required>"
    )
    assert set(_matches_all(html, "form:invalid, fieldset:invalid")) == {
        "f1",
        "fs1",
        "fs2",
        "f3",
    }
    assert set(_matches_all(html, "form:valid, fieldset:valid")) == {
        "fs3",
        "fs4",
        "f2",
    }


def test_hook_overrides_validity_defaults_and_bubbles_to_form():
    class _Node:
        def __init__(self, local_name, attrs=None, children=(), hook=None):
            self.local_name = local_name
            self.attrs = dict(attrs or {})
            self.parent_element = None
            self.previous_element_sibling = None
            self.next_element_sibling = None
            self._children = list(children)
            self._hook = hook
            for idx, ch in enumerate(self._children):
                ch.parent_element = self
                if idx > 0:
                    ch.previous_element_sibling = self._children[idx - 1]
                    self._children[idx - 1].next_element_sibling = ch

        def get_attribute(self, name):
            return self.attrs.get(name)

        def element_children(self):
            return iter(self._children)

        def pseudo_class_state(self, name):
            return self._hook(name) if self._hook else None

    inp = _Node(
        "input", {"type": "text"}, hook=lambda n: True if n == "invalid" else None
    )
    form = _Node("form", children=(inp,))
    cache = {}
    assert selectors.compile(":invalid").matches(inp, cache) is True
    assert selectors.compile("form:invalid").matches(form, cache) is True
