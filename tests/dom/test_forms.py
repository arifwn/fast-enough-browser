import pytest

from fastenough import dom
from fastenough.css import selectors
from fastenough.css.cascade import StyleResolver
from fastenough.dom import forms


def page(html):
    return dom.parse(f"<!DOCTYPE html>{html}")


def q(document, selector):
    element = document.query_selector(selector)
    assert element is not None, selector
    return element


def matches(element, selector):
    return selectors.compile(selector).matches(element)


def submit(document, html_form="form", **kwargs):
    kwargs.setdefault("document_url", "http://h/dir/page?old=1#frag")
    return forms.submission(q(document, html_form), **kwargs)


def test_only_controls_carry_state():
    document = page("<div><input><textarea></textarea><p></p>")
    assert isinstance(q(document, "input"), dom.ControlElement)
    assert isinstance(q(document, "textarea"), dom.ControlElement)
    assert type(q(document, "div")) is dom.Element


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        ('value="a\nb"', "ab"),
        ('type=url value="  http://x/  "', "http://x/"),
        ('type=email multiple value=" a@b , c@d "', "a@b,c@d"),
        ("type=number value=abc", ""),
        ("type=number value=1.5", "1.5"),
        ("type=date value=2026-02-30", ""),
        ("type=datetime-local value='2026-01-02 03:04:00'", "2026-01-02T03:04"),
        ("type=color value=#ABCDEF", "#abcdef"),
        ("type=color value=red", "#000000"),
        ("type=range", "50"),
        ("type=range value=500", "100"),
        ("type=range min=0 max=10 step=4 value=7", "8"),
        ("type=checkbox", "on"),
        ("type=hidden value=' x '", " x "),
    ],
)
def test_value_sanitization(attributes, expected):
    document = page(f"<input {attributes}>")
    assert forms.value(q(document, "input")) == expected


def test_dirty_value_and_attribute_changes():
    document = page("<input value=a><textarea>\nb\n</textarea>")
    field, area = q(document, "input"), q(document, "textarea")
    assert field.control_value() is None
    assert forms.value(area) == "b\n"
    forms.set_value(field, "typed\n")
    field.set_attribute("value", "new")
    assert forms.value(field) == "typed"
    forms.set_value(area, "x\r\ny")
    assert forms.value(area) == "x\ny"


def test_checkedness_and_radio_group():
    document = page(
        "<form><input type=radio name=r id=a checked><input type=radio name=r id=b "
        "checked><input type=radio name=r id=c></form><input type=radio name=r id=d>"
    )
    a, b, c, d = (q(document, f"#{i}") for i in "abcd")
    assert not forms.checkedness(a)
    assert forms.checkedness(b)
    forms.set_checked(c, True)
    assert [forms.checkedness(e) for e in (a, b, c, d)] == [False, False, True, False]
    assert matches(c, ":checked")
    assert not matches(b, ":checked")
    forms.set_checked(d, True)
    assert forms.checkedness(c)  # another form owner is another group


def test_select_selectedness():
    document = page(
        "<select><option disabled>a<option> b  c <optgroup><option value=v>d"
        "</optgroup></select><select multiple><option selected>1<option selected>2"
        "</select><select size=3><option>z</select>"
    )
    single, multiple, sized = document.query_selector_all("select")
    assert forms.value(single) == "b c"
    last = forms.options(single)[2]
    forms.set_selected(last, True)
    assert forms.value(single) == "v"
    assert [matches(o, ":checked") for o in forms.options(single)] == [
        False,
        False,
        True,
    ]
    assert len(forms.selected_options(multiple)) == 2
    assert forms.selected_options(sized) == []


def test_reset():
    document = page(
        "<form><input value=a><input type=checkbox><textarea>t</textarea>"
        "<select><option>1<option>2</select></form>"
    )
    text, box = document.query_selector_all("input")
    area, select = q(document, "textarea"), q(document, "select")
    forms.set_value(text, "z")
    forms.set_checked(box, True)
    forms.set_value(area, "u")
    forms.set_value(select, "2")
    forms.reset(q(document, "form"))
    assert forms.value(text) == "a"
    assert not forms.checkedness(box)
    assert forms.value(area) == "t"
    assert forms.value(select) == "1"


def test_clone_copies_state():
    document = page("<input type=checkbox><input>")
    box, text = document.query_selector_all("input")
    forms.set_checked(box, True)
    forms.set_value(text, "v")
    assert forms.checkedness(box.clone())
    assert forms.value(text.clone()) == "v"


def test_form_owner():
    document = page(
        "<table><form id=f><tr><td><input name=a></table></form>"
        "<input name=b form=f><form id=g><input name=c></form><input name=d form=no>"
    )
    f = q(document, "#f")
    a, b, c, d = document.query_selector_all("input")
    assert forms.form_owner(a) is f
    assert forms.form_owner(b) is f
    assert forms.form_owner(c) is q(document, "#g")
    assert forms.form_owner(d) is None
    assert forms.form_elements(f) == [a, b]


def test_validity_follows_live_state():
    document = page(
        "<form><input required><input type=email><textarea required></textarea>"
        "<input type=checkbox required></form>"
    )
    text, email = document.query_selector_all("input")[:2]
    area = q(document, "textarea")
    box = q(document, "[type=checkbox]")
    form = q(document, "form")
    assert matches(text, ":invalid")
    forms.set_value(text, "x")
    forms.set_value(email, "nope")
    assert matches(text, ":valid")
    assert matches(email, ":invalid")
    assert forms.invalid_controls(form) == [email, area, box]
    forms.set_value(email, "a@b")
    forms.set_value(area, "y")
    forms.set_checked(box, True)
    assert forms.invalid_controls(form) == []


def test_placeholder_shown_follows_live_value():
    document = page("<input placeholder=p>")
    field = q(document, "input")
    assert matches(field, ":placeholder-shown")
    forms.set_value(field, "x")
    assert not matches(field, ":placeholder-shown")


def test_get_submission():
    document = page(
        "<form action=../s><input name=q value='a b'><input type=hidden name=_charset_>"
        "<input type=checkbox name=c><input type=checkbox name=d checked value=1>"
        "<input name=off disabled value=1><fieldset disabled><input name=fs></fieldset>"
        "<datalist><input name=dl></datalist><input value=noname>"
        "<select name=s><option>x</select><textarea name=t dirname=t.dir>l1\nl2"
        "</textarea><input type=file name=f><button name=b value=1>go</button>"
        "<button name=other>x</button></form>"
    )
    button = q(document, "button[name=b]")
    result = submit(document, submitter=button)
    assert result == forms.FormSubmission(
        "GET",
        "http://h/s?q=a+b&_charset_=UTF-8&d=1&s=x&t=l1%0D%0Al2&t.dir=ltr&f=&b=1",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("enctype", "content_type", "body"),
    [
        ("", "application/x-www-form-urlencoded", b"a=1&x=2&y=3"),
        ("text/plain", "text/plain", b"a=1\r\nx=2\r\ny=3\r\n"),
    ],
)
def test_post_submission_with_image_button(enctype, content_type, body):
    document = page(
        f"<form method=post enctype='{enctype}' action=/p><input name=a value=1>"
        "<input type=image></form>"
    )
    result = submit(document, submitter=q(document, "[type=image]"), coordinates=(2, 3))
    assert result == forms.FormSubmission("POST", "http://h/p", body, content_type)


def test_submitter_overrides():
    document = page(
        "<form action=/a><button formaction=/b formmethod=post "
        "formenctype=multipart/form-data name=n>x</button></form>"
    )
    result = submit(document, submitter=q(document, "button"))
    assert (result.method, result.url) == ("POST", "http://h/b")
    assert result.content_type.startswith("multipart/form-data; boundary=")
    assert b'name="n"' in result.body


def test_document_encoding_and_accept_charset():
    document = dom.parse_bytes(
        b"<meta charset=windows-1251><form><input name=q></form>"
    )
    forms.set_value(q(document, "input"), "Ж")
    assert submit(document).url.endswith("?q=%C6#frag")
    q(document, "form").set_attribute("accept-charset", "bogus utf-8")
    assert submit(document).url.endswith("?q=%D0%96#frag")


@pytest.mark.parametrize(
    "form",
    [
        "<form method=dialog>",
        "<form action=javascript:x()>",
        "<form action=mailto:a@b>",
    ],
)
def test_submissions_that_go_nowhere(form):
    assert submit(page(form)) is None


def test_implicit_submission():
    document = page(
        "<form id=one><input></form><form id=two><input><input></form>"
        "<form id=btn><input><input><button>b</button></form>"
        "<form id=dis><input><button disabled>b</button></form><input id=none>"
    )

    def enter(selector):
        return forms.implicit_submission(q(document, selector))

    assert enter("#one input") == (q(document, "#one"), None)
    assert enter("#two input") is None
    assert enter("#btn input") == (q(document, "#btn"), q(document, "button"))
    assert enter("#dis input") is None
    assert enter("#none") is None


def test_focus_and_target_states():
    document = page("<div><p><a href=x>a</a></p></div><p id=t></p>")
    link, div = q(document, "a"), q(document, "div")
    assert not matches(link, ":focus")
    dom.set_focused_element(document, link, visible=False)
    dom.set_target_element(document, q(document, "#t"))
    assert dom.focused_element(document) is link
    assert matches(link, ":focus")
    assert not matches(link, ":focus-visible")
    assert matches(div, ":focus-within")
    assert not matches(q(document, "#t"), ":focus")
    assert matches(q(document, "#t"), ":target")
    assert not matches(link, ":target")
    dom.set_focused_element(document, link)
    assert matches(link, ":focus-visible")
    dom.set_focused_element(document, None)
    assert not matches(div, ":focus-within")


def test_checked_rules_in_the_cascade():
    document = page("<style>:checked+b{color:red}</style><input type=checkbox><b>x</b>")
    from fastenough.css import document_stylesheets

    sheets = document_stylesheets(document)
    bold = q(document, "b")
    before = StyleResolver(author=sheets).computed_style(bold)["color"]
    forms.set_checked(q(document, "input"), True)
    assert StyleResolver(author=sheets).computed_style(bold)["color"] != before
