"""Mutation observers and records (DOM Standard §4.3), with ports of
web-platform-tests ``dom/nodes/MutationObserver-*.html``.

Range, normalize(), replaceChildren(), the outerHTML setter,
ProcessingInstruction and Attr have no counterpart here, so those cases are
not ported.
"""

from __future__ import annotations

import gc

import pytest

from fastenough import dom
from fastenough.dom import MutationObserver, mutation
from fastenough.dom._agent import agent

XML = dom.XML_NAMESPACE
EXAMPLE = "http://example.org/"


def _element(markup):
    """The first element of ``markup`` parsed into a body."""
    return dom.parse(f"<body>{markup}</body>").body.children[0]


def _observe(target, **options):
    observer = MutationObserver(lambda records, observer: None)
    observer.observe(target, **options)
    return observer


def _fields(record):
    return (
        record.type,
        record.target,
        record.attribute_name,
        record.attribute_namespace,
        record.old_value,
        list(record.added_nodes),
        list(record.removed_nodes),
        record.previous_sibling,
        record.next_sibling,
    )


def _expect(
    type,
    target,
    name=None,
    namespace=None,
    old=None,
    added=(),
    removed=(),
    previous=None,
    next=None,
):
    return (
        type,
        target,
        name,
        namespace,
        old,
        list(added),
        list(removed),
        previous,
        next,
    )


def _check(observer, *expected):
    assert [_fields(r) for r in observer.take_records()] == list(expected)


def _attr(target, name, old=None, namespace=None):
    return _expect("attributes", target, name, namespace, old)


def _text_fragment(document):
    fragment = document.create_document_fragment()
    fragment.append(document.create_text_node("11"))
    fragment.append(document.create_text_node("22"))
    return fragment


# --- MutationObserver-childList.html ----------------------------------------


def test_wpt_text_content_replaces_children():
    target = _element("<p><span>text content</span></p>")
    old = target.child_nodes[0]
    observer = _observe(target, child_list=True)
    target.text_content = "new data"
    _check(
        observer,
        _expect("childList", target, added=[target.child_nodes[0]], removed=[old]),
    )


def test_wpt_text_content_on_empty_element_and_emptying():
    target = _element("<p></p>")
    observer = _observe(target, child_list=True, attributes=True)
    target.text_content = ""
    target.set_attribute("class", "dummy")
    _check(observer, _attr(target, "class"))
    target.text_content = "new data"
    text = target.child_nodes[0]
    _check(observer, _expect("childList", target, added=[text]))
    target.text_content = ""
    _check(observer, _expect("childList", target, removed=[text]))


def _two_spans(markup="<p><span>text content</span></p><p><span>d</span></p>"):
    body = dom.parse(f"<body>{markup}</body>").body
    return body.children


def test_wpt_insert_before_from_elsewhere():
    target, other = _two_spans()
    new, first = other.children[0], target.children[0]
    observer = _observe(target, child_list=True)
    other_observer = _observe(other, child_list=True)
    target.insert_before(new, first)
    _check(observer, _expect("childList", target, added=[new], next=first))
    _check(other_observer, _expect("childList", other, removed=[new]))


def test_wpt_insert_before_reorders():
    target = _element("<p><span>AN</span><span>CH</span><span>GED</span></p>")
    a, b, c = target.children
    observer = _observe(target, child_list=True)
    target.insert_before(b, a)
    _check(
        observer,
        _expect("childList", target, removed=[b], previous=a, next=c),
        _expect("childList", target, added=[b], next=a),
    )


def test_wpt_append_reorders():
    target = _element("<p><span>CH</span><span>GED</span><span>AN</span></p>")
    a, b, c = target.children
    observer = _observe(target, child_list=True)
    target.append(b)
    _check(
        observer,
        _expect("childList", target, removed=[b], previous=a, next=c),
        _expect("childList", target, added=[b], previous=c),
    )


@pytest.mark.parametrize("append", [True, False])
def test_wpt_fragment_insertion(append):
    target = _element("<p><span>text content</span></p>")
    first = target.children[0]
    document = dom.parse("")
    fragment = _text_fragment(document)
    one, two = fragment.child_nodes
    on_fragment = _observe(fragment, child_list=True)
    observer = _observe(target, child_list=True)
    target.insert_before(fragment, None if append else first)
    _check(on_fragment, _expect("childList", fragment, removed=[one, two]))
    where = {"previous": first} if append else {"next": first}
    _check(observer, _expect("childList", target, added=[one, two], **where))


def test_wpt_empty_fragment_insertion_queues_nothing():
    target = _element("<p></p>")
    observer = _observe(target, child_list=True)
    target.append(dom.parse("").create_document_fragment())
    _check(observer)


def test_wpt_append_to_detached_element():
    document = dom.parse("")
    target, child = document.create_element("p"), document.create_element("span")
    observer = _observe(target, child_list=True)
    target.append(child)
    _check(observer, _expect("childList", target, added=[child]))


def test_wpt_replace_child():
    target, other = _two_spans()
    old, new = target.children[0], other.children[0]
    observer = _observe(target, child_list=True)
    target.replace_child(new, old)
    _check(observer, _expect("childList", target, added=[new], removed=[old]))


def test_wpt_replace_child_moving_the_new_node_away():
    source, other = _two_spans()
    new, old = source.children[0], other.children[0]
    observer = _observe(source, child_list=True)
    other.replace_child(new, old)
    _check(observer, _expect("childList", source, removed=[new]))


def test_wpt_replace_child_within_the_parent():
    target = _element("<p><span>NO </span><span>CHANGED</span></p>")
    a, b = target.children
    observer = _observe(target, child_list=True)
    target.replace_child(b, a)
    _check(
        observer,
        _expect("childList", target, removed=[b], previous=a),
        _expect("childList", target, added=[b], removed=[a]),
    )


def test_replace_child_with_its_previous_sibling():
    target = _element("<p><b></b><i></i></p>")
    b, i = target.children
    observer = _observe(target, child_list=True)
    target.replace_child(b, i)
    _check(
        observer,
        _expect("childList", target, removed=[b], next=i),
        _expect("childList", target, added=[b], removed=[i]),
    )


def test_wpt_replace_child_with_itself():
    target = _element("<p><span>text content</span></p>")
    child = target.children[0]
    observer = _observe(target, child_list=True)
    assert target.replace_child(child, child) is child
    _check(
        observer,
        _expect("childList", target, removed=[child]),
        _expect("childList", target, added=[child]),
    )
    assert target.child_nodes == [child]


def test_insert_before_itself_is_a_move():
    target = _element("<p><b></b><i></i></p>")
    b, i = target.children
    observer = _observe(target, child_list=True)
    target.insert_before(b, b)
    _check(
        observer,
        _expect("childList", target, removed=[b], next=i),
        _expect("childList", target, added=[b], next=i),
    )


def test_wpt_remove_child():
    target = _element("<p><span>text content</span></p>")
    child = target.children[0]
    observer = _observe(target, child_list=True)
    child.remove()
    child.remove()
    _check(observer, _expect("childList", target, removed=[child]))


def test_replace_with_several_nodes_is_one_record():
    target = _element("<p><b></b><i></i><u></u></p>")
    b, i, u = target.children
    document = dom.parse("")
    new = document.create_element("s")
    observer = _observe(target, child_list=True)
    i.replace_with(new, u)
    _check(
        observer,
        # u moves into the fragment that holds the new nodes.
        _expect("childList", target, removed=[u], previous=i),
        _expect("childList", target, added=[new, u], removed=[i], previous=b),
    )
    assert target.child_nodes == [b, new, u]


def test_replace_with_itself_among_the_nodes():
    target = _element("<p><b></b><i></i><u></u></p>")
    b, i, u = target.children
    observer = _observe(target, child_list=True)
    i.replace_with(u, i)
    assert target.child_nodes == [b, u, i]
    assert observer.take_records()[-1].added_nodes == (u, i)


def test_replace_with_nothing_removes():
    target = _element("<p><b></b></p>")
    b = target.children[0]
    observer = _observe(target, child_list=True)
    b.replace_with()
    _check(observer, _expect("childList", target, removed=[b]))


# The same operations must build the same tree with and without an observer.
def _operations(body):
    document = body.parent.parent
    a, b, c = body.children
    fragment = _text_fragment(document)
    body.append(a)
    body.insert_before(c, b)
    body.insert_before(c, c)
    body.replace_child(b, c)
    body.replace_child(b, b)
    a.replace_with(c, a, fragment)
    b.text_content = "x"
    c.inner_html = "<i>y</i><!--z-->"
    b.child_nodes[0].split_text(0)
    a.class_list.add("k")
    c.remove()


def test_observing_changes_nothing_in_the_tree():
    markup = "<body><p>1</p><div>2</div><span>3</span></body>"
    plain, watched = dom.parse(markup), dom.parse(markup)
    _operations(plain.body)
    observer = _observe(watched, child_list=True, subtree=True, attributes=True)
    _operations(watched.body)
    assert plain.outer_html == watched.outer_html
    assert observer.take_records()
    for node in watched.body.descendants():
        assert node.parent is not None
        assert node in node.parent.child_nodes


# --- MutationObserver-attributes.html ---------------------------------------


@pytest.mark.parametrize(
    ("markup", "options", "operation", "expected"),
    [
        ("<p id=n></p>", {}, lambda p: p.set_attribute("id", "n0"), [("id", None)]),
        (
            "<p id=n></p>",
            {"old": 1},
            lambda p: p.set_attribute("id", ""),
            [("id", "n")],
        ),
        (
            "<p id=n></p>",
            {"old": 1},
            lambda p: (p.set_attribute("id", "n"), p.set_attribute("class", "c")),
            [("id", "n"), ("class", None)],
        ),
        (
            "<p class='c01'></p>",
            {"old": 1},
            lambda p: p.set_attribute("class", "c01"),
            [("class", "c01")],
        ),
        (
            "<p></p>",
            {"old": 1},
            lambda p: p.class_list.add("c01"),
            [("class", None)],
        ),
        (
            "<p></p>",
            {},
            lambda p: p.class_list.add("c01", "c02", "c03"),
            [("class", None)],
        ),
        (
            "<p class='c01 c02'></p>",
            {"old": 1},
            lambda p: p.class_list.add("c02"),
            [("class", "c01 c02")],
        ),
        (
            "<p class='c01 c02'></p>",
            {"old": 1},
            lambda p: p.class_list.remove("c01"),
            [("class", "c01 c02")],
        ),
        (
            "<p class='c01 c02'></p>",
            {"old": 1},
            lambda p: p.class_list.remove("c03"),
            [("class", "c01 c02")],
        ),
        ("<p></p>", {}, lambda p: p.class_list.remove("c03"), []),
        (
            "<p class='c01 c02'></p>",
            {"old": 1},
            lambda p: p.class_list.toggle("c01"),
            [("class", "c01 c02")],
        ),
        (
            "<p class='c01 c02'></p>",
            {"old": 1},
            lambda p: p.class_list.toggle("c01", False),
            [("class", "c01 c02")],
        ),
        ("<p class=c></p>", {}, lambda p: p.class_list.toggle("x", False), []),
        ("<p class=c></p>", {}, lambda p: p.class_list.toggle("c", True), []),
        (
            "<p class=c></p>",
            {},
            lambda p: p.class_list.toggle("x", True),
            [("class", None)],
        ),
        ("<p class=c></p>", {}, lambda p: p.class_list.replace("x", "y"), []),
        (
            "<p></p>",
            {},
            lambda p: p.set_attribute("classname", "c01"),
            [("classname", None)],
        ),
        (
            "<p class=c01></p>",
            {"old": 1},
            lambda p: p.remove_attribute("class"),
            [("class", "c01")],
        ),
        ("<p></p>", {}, lambda p: p.remove_attribute("class"), []),
        ("<p></p>", {}, lambda p: p.remove_attribute_ns(EXAMPLE, "private"), []),
    ],
)
def test_wpt_attribute_records(markup, options, operation, expected):
    target = _element(markup)
    observer = _observe(
        target, attributes=True, attribute_old_value=bool(options.get("old"))
    )
    operation(target)
    _check(observer, *[_attr(target, name, old) for name, old in expected])


@pytest.mark.parametrize("tokens", [("c01", "", "c03"), ("c01", "c 02", "c03")])
def test_wpt_invalid_class_token_queues_nothing(tokens):
    target = _element("<p></p>")
    observer = _observe(target, attributes=True)
    with pytest.raises(ValueError, match="token"):
        target.class_list.add(*tokens)
    _check(observer)


def test_wpt_namespaced_attributes():
    target = _element("<p></p>")
    observer = _observe(target, attributes=True, attribute_old_value=True)
    target.set_attribute_ns(EXAMPLE, "private", "42")
    target.set_attribute_ns(XML, "xml:lang", "42")
    target.set_attribute_ns(EXAMPLE, "private", "43")
    target.remove_attribute_ns(EXAMPLE, "private")
    target.remove_attribute_ns(XML, "xml:lang")  # The name is "lang".
    target.remove_attribute_ns(XML, "lang")
    _check(
        observer,
        _attr(target, "private", namespace=EXAMPLE),
        _attr(target, "lang", namespace=XML),
        _attr(target, "private", "42", EXAMPLE),
        _attr(target, "private", "43", EXAMPLE),
        _attr(target, "lang", "42", XML),
    )
    assert dict(target.attributes) == {}


@pytest.mark.parametrize(
    ("options", "names"),
    [
        ({"attribute_filter": ["id"], "attribute_old_value": True}, ["id"]),
        ({"attribute_filter": ["id", "class"]}, ["id", "class"]),
        ({"attribute_old_value": True}, ["id", "class", "lang"]),
    ],
)
def test_wpt_attribute_filter_and_implied_attributes(options, names):
    target = _element("<p id=n class=c01></p>")
    observer = _observe(target, **options)
    target.set_attribute("id", "abc")
    target.set_attribute("class", "c02")
    target.set_attribute("lang", "fr")
    assert [r.attribute_name for r in observer.take_records()] == names


def test_attribute_filter_skips_namespaced_attributes():
    target = _element("<p></p>")
    observer = _observe(target, attribute_filter=["lang"])
    target.set_attribute_ns(XML, "xml:lang", "1")
    _check(observer)


def test_wpt_child_list_false_gives_no_child_list_records():
    target = _element("<p>x</p>")
    observer = _observe(target, subtree=True, child_list=False, attributes=True)
    target.text_content = "CHANGED"
    target.set_attribute("id", "abc")
    _check(observer, _attr(target, "id"))


# --- MutationObserver-characterData.html ------------------------------------


@pytest.mark.parametrize(
    ("start", "operation", "end"),
    [
        ("text content", lambda n: setattr(n, "data", "NEW VALUE"), "NEW VALUE"),
        ("CHAN", lambda n: n.append_data("GED"), "CHANGED"),
        ("CHANGED", lambda n: n.append_data(""), "CHANGED"),
        ("CHGED", lambda n: n.insert_data(2, "AN"), "CHANGED"),
        ("CHANGED", lambda n: n.insert_data(2, ""), "CHANGED"),
        ("CCCHANGED", lambda n: n.delete_data(0, 2), "CHANGED"),
        ("CCCHANGED", lambda n: n.replace_data(0, 2, "CH"), "CHCHANGED"),
        ("CHANGED", lambda n: n.replace_data(0, 0, "CH"), "CHCHANGED"),
        ("CHANN", lambda n: setattr(n, "text_content", "CHANGED"), "CHANGED"),
    ],
    ids=[
        "data",
        "append",
        "append-empty",
        "insert",
        "insert-empty",
        "delete",
        "replace",
        "replace-nothing",
        "text-content",
    ],
)
@pytest.mark.parametrize("comment", [False, True])
def test_wpt_character_data(start, operation, end, comment):
    document = dom.parse("")
    node = (document.create_comment if comment else document.create_text_node)(start)
    plain = _observe(node, character_data=True)
    old = _observe(node, character_data_old_value=True)
    operation(node)
    assert node.data == end
    _check(plain, _expect("characterData", node))
    _check(old, _expect("characterData", node, old=start))


def test_wpt_data_change_after_an_empty_delete():
    node = dom.parse("").create_text_node("CHANGED")
    observer = _observe(node, character_data=True, character_data_old_value=True)
    node.delete_data(0, 0)
    node.data = "n31"
    assert [r.old_value for r in observer.take_records()] == ["CHANGED", "CHANGED"]


# --- MutationObserver-takeRecords.html, -disconnect.html --------------------


def test_wpt_take_records():
    target = _element("<p id=n00></p>")

    def unreachable(records, observer):
        raise AssertionError("the callback should not run")

    observer = MutationObserver(unreachable)
    observer.observe(
        target,
        subtree=True,
        child_list=True,
        attributes=True,
        character_data=True,
        attribute_old_value=True,
        character_data_old_value=True,
    )
    target.set_attribute("id", "foo")
    target.set_attribute("id", "bar")
    target.set_attribute("class", "bar")
    target.text_content = "old data"
    text = target.child_nodes[0]
    text.data = "new data"
    _check(
        observer,
        _attr(target, "id", "n00"),
        _attr(target, "id", "foo"),
        _attr(target, "class"),
        _expect("childList", target, added=[text]),
        _expect("characterData", text, old="old data"),
    )
    _check(observer)


def test_wpt_disconnect_discards_records():
    body = dom.parse("<body><p id=n00></p></body>").body
    target = body.children[0]
    deliveries, others = [], []
    watcher = MutationObserver(lambda records, o: others.extend(records))
    watcher.observe(body, subtree=True, attributes=True)
    observer = MutationObserver(lambda records, o: deliveries.append(records))
    observer.observe(target, attributes=True)
    target.set_attribute("id", "foo")
    target.set_attribute("id", "bar")
    observer.disconnect()
    observer.observe(target, attributes=True, attribute_old_value=True)
    target.set_attribute("id", "latest")
    observer.disconnect()
    observer.observe(target, attributes=True, attribute_old_value=True)
    target.set_attribute("id", "n0000")
    target.parent.parent.parent.notify_mutation_observers()
    assert len(others) == 4
    assert [[(r.attribute_name, r.old_value) for r in d] for d in deliveries] == [
        [("id", "latest")]
    ]


# --- MutationObserver-inner-outer.html (outerHTML has no setter) -------------


def test_wpt_inner_html_is_one_record():
    target = _element("<p>old text</p>")
    old = target.child_nodes[0]
    observer = _observe(target, child_list=True, attributes=True)
    target.inner_html = "new text"
    new = target.child_nodes[0]
    target.set_attribute("class", "c01")
    _check(
        observer,
        _expect("childList", target, added=[new], removed=[old]),
        _attr(target, "class"),
    )
    target.inner_html = "<span>new</span><span>text</span>"
    _check(
        observer,
        _expect("childList", target, added=target.child_nodes, removed=[new]),
    )


def test_inner_html_of_a_template_changes_its_contents():
    template = _element("<template><i></i></template>")
    on_contents = _observe(template.content, child_list=True)
    on_template = _observe(template, child_list=True, subtree=True)
    template.inner_html = "<b></b>"
    assert len(on_contents.take_records()) == 1
    _check(on_template)


# --- observe() options -------------------------------------------------------


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"child_list": False},
        {"subtree": True},
        {"attributes": False, "character_data": False},
        {"child_list": True, "attributes": False, "attribute_old_value": True},
        {"child_list": True, "attributes": False, "attribute_filter": []},
        {"child_list": True, "character_data": False, "character_data_old_value": True},
        {"attributes": True, "attribute_filter": "id"},
    ],
)
def test_invalid_options(options):
    observer = MutationObserver(print)
    with pytest.raises(TypeError):
        observer.observe(dom.parse(""), **options)


@pytest.mark.parametrize(
    "options",
    [
        {"attribute_old_value": False},
        {"attribute_filter": []},
        {"character_data_old_value": False},
        {"child_list": True, "attributes": False, "attribute_old_value": False},
    ],
)
def test_implied_options(options):
    MutationObserver(print).observe(dom.parse(""), **options)


def test_types_are_checked():
    with pytest.raises(TypeError):
        MutationObserver(None)
    with pytest.raises(TypeError):
        MutationObserver(print).observe(dom.EventTarget(), child_list=True)


def test_observing_again_replaces_the_options():
    target = _element("<p></p>")
    observer = _observe(target, child_list=True)
    observer.observe(target, attributes=True)
    target.text_content = "x"
    target.set_attribute("id", "a")
    _check(observer, _attr(target, "id"))


def test_one_record_per_observer_keeps_the_old_value_of_any_registration():
    body = dom.parse("<body><p id=a></p></body>").body
    target = body.children[0]
    observer = _observe(body, subtree=True, attributes=True, attribute_old_value=True)
    observer.observe(target, attributes=True)
    target.set_attribute("id", "b")
    _check(observer, _attr(target, "id", "a"))


def test_without_subtree_descendants_are_ignored():
    body = dom.parse("<body><p><i></i></p></body>").body
    observer = _observe(body, child_list=True, attributes=True)
    body.children[0].children[0].set_attribute("a", "1")
    body.children[0].children[0].remove()
    _check(observer)


# --- transient registered observers ------------------------------------------


def _removed_subtree():
    body = dom.parse("<body><div><p><i></i></p></div></body>").body
    return body, body.children[0], body.children[0].children[0]


def test_removed_nodes_stay_observed_until_delivery():
    body, div, p = _removed_subtree()
    observer = _observe(body, subtree=True, child_list=True, attributes=True)
    div.remove()
    p.set_attribute("a", "1")
    assert [r.type for r in observer.take_records()] == ["childList", "attributes"]
    i = p.children[0]
    i.remove()  # A second level: the transient registration carries on.
    i.set_attribute("b", "1")
    assert [r.type for r in observer.take_records()] == ["childList", "attributes"]
    body.parent.parent.notify_mutation_observers()
    p.set_attribute("a", "2")
    i.set_attribute("b", "2")
    _check(observer)


def test_delivery_drops_transients_even_without_records():
    body, div, p = _removed_subtree()
    observer = _observe(body, subtree=True, attributes=True)
    div.remove()
    assert agent.pending
    body.parent.parent.notify_mutation_observers()
    p.set_attribute("a", "1")
    _check(observer)


def test_observing_again_drops_the_transients_of_that_registration():
    body, div, p = _removed_subtree()
    observer = _observe(body, subtree=True, attributes=True)
    div.remove()
    observer.observe(body, subtree=True, attributes=True)
    p.set_attribute("a", "1")
    _check(observer)


def test_disconnect_drops_transients():
    body, div, p = _removed_subtree()
    observer = _observe(body, subtree=True, attributes=True)
    div.remove()
    observer.disconnect()
    p.set_attribute("a", "1")
    _check(observer)


# --- delivery -----------------------------------------------------------------


def test_observers_are_notified_in_creation_order():
    body = dom.parse("<body><a></a><b></b></body>").body
    order = []
    first = MutationObserver(lambda r, o: order.append("first"))
    second = MutationObserver(lambda r, o: order.append("second"))
    second.observe(body.children[0], attributes=True)
    first.observe(body.children[1], attributes=True)
    body.children[0].set_attribute("x", "1")
    body.children[1].set_attribute("x", "1")
    body.parent.parent.notify_mutation_observers()
    assert order == ["first", "second"]


def test_callback_gets_records_and_observer_and_may_mutate():
    document = dom.parse("<body></body>")
    calls = []

    def callback(records, observer):
        calls.append((len(records), observer))
        document.notify_mutation_observers()  # Re-entered: does nothing.
        if len(calls) < 3:
            document.body.set_attribute("x", str(len(calls)))

    observer = _observe_with(callback, document.body, attributes=True)
    document.body.set_attribute("x", "0")
    assert calls == []
    document.notify_mutation_observers()
    assert calls == [(1, observer)] * 3


def _observe_with(callback, target, **options):
    observer = MutationObserver(callback)
    observer.observe(target, **options)
    return observer


def test_callback_exceptions_are_reported_and_others_still_run():
    document = dom.parse("<body></body>")
    errors, calls = [], []
    keep = [
        _observe_with(lambda r, o: 1 / 0, document.body, attributes=True),
        _observe_with(lambda r, o: calls.append(1), document.body, attributes=True),
    ]
    previous = dom.set_exception_reporter(lambda error, cb: errors.append(error))
    try:
        document.body.set_attribute("x", "1")
        document.notify_mutation_observers()
    finally:
        dom.set_exception_reporter(previous)
    assert keep
    assert calls == [1]
    assert [type(e) for e in errors] == [ZeroDivisionError]


def test_microtask_hook_is_asked_once_per_delivery():
    document = dom.parse("<body></body>")
    queued, delivered = [], []
    observer = _observe_with(
        lambda r, o: delivered.append(len(r)), document.body, attributes=True
    )
    previous = dom.set_mutation_microtask_hook(queued.append)
    try:
        document.body.set_attribute("x", "1")
        document.body.set_attribute("x", "2")
        assert len(queued) == 1
        assert delivered == []
        queued.pop()()
        assert delivered == [2]
        document.body.set_attribute("x", "3")
        assert len(queued) == 1
        queued.pop()()
        assert delivered == [2, 1]
    finally:
        dom.set_mutation_microtask_hook(previous)
        observer.disconnect()


def test_hook_set_after_a_mutation_is_asked_at_once():
    document = dom.parse("<body></body>")
    queued, delivered = [], []
    observer = _observe_with(
        lambda r, o: delivered.append(len(r)), document.body, attributes=True
    )
    document.body.set_attribute("x", "1")
    previous = dom.set_mutation_microtask_hook(queued.append)
    try:
        assert len(queued) == 1
        queued.pop()()
        assert delivered == [1]
    finally:
        dom.set_mutation_microtask_hook(previous)
        observer.disconnect()


def test_disconnect_releases_a_pending_observer():
    document = dom.parse("<body></body>")
    observer = _observe(document.body, attributes=True)
    document.body.set_attribute("x", "1")
    assert observer in agent.pending
    observer.disconnect()
    assert observer not in agent.pending


def test_gate_is_closed_again_without_observers():
    gc.collect()
    before = len(mutation._OBSERVING)
    document = dom.parse("<body></body>")
    observer = _observe(document, subtree=True, child_list=True)
    assert len(mutation._OBSERVING) == before + 1
    observer.disconnect()
    assert len(mutation._OBSERVING) == before
    other = _observe(document, child_list=True)
    del other, document
    gc.collect()
    assert len(mutation._OBSERVING) == before


def test_parsing_queues_nothing():
    document = dom.parse("<body></body>")
    observer = _observe(document, subtree=True, child_list=True, attributes=True)
    dom.parse("<p a=1>x<b></p>y</b><table>z<tr></table>")
    _check(observer)


# --- CharacterData methods ----------------------------------------------------


def test_substring_data_and_offsets():
    node = dom.parse("").create_text_node("abcdef")
    assert node.length == 6
    assert node.substring_data(1, 2) == "bc"
    assert node.substring_data(4, 100) == node.substring_data(4, -1) == "ef"
    node.replace_data(4, 100, "X")
    assert node.data == "abcdX"
    node.data = None
    assert node.data == ""
    for offset in (-1, 1):
        with pytest.raises(dom.IndexSizeError):
            node.substring_data(offset, 1)
        with pytest.raises(dom.IndexSizeError):
            node.insert_data(offset, "a")


def test_split_text():
    body = dom.parse("<body>abcdef</body>").body
    text = body.child_nodes[0]
    observer = _observe(
        body,
        subtree=True,
        child_list=True,
        character_data=True,
        character_data_old_value=True,
    )
    rest = text.split_text(2)
    assert (text.data, rest.data) == ("ab", "cdef")
    assert body.child_nodes == [text, rest]
    _check(
        observer,
        _expect("childList", body, added=[rest], previous=text),
        _expect("characterData", text, old="abcdef"),
    )
    detached = dom.parse("").create_text_node("xy")
    assert detached.split_text(2).data == ""
    assert detached.data == "xy"
    with pytest.raises(dom.IndexSizeError):
        detached.split_text(3)


def test_text_content_setter_on_other_nodes():
    document = dom.parse("<!DOCTYPE html><body><!--c--></body>")
    document.text_content = "x"
    document.doctype.text_content = "x"
    comment = document.body.child_nodes[0]
    comment.text_content = "d"
    assert (comment.data, document.outer_html) == (
        "d",
        "<!DOCTYPE html><html><head></head><body><!--d--></body></html>",
    )
