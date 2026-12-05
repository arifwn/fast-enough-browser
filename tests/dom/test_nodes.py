import random

import pytest

from fastenough import dom


def child_tags(parent):
    return [child.tag_name for child in parent.children]


def test_hierarchy_request_error_is_a_value_error():
    assert issubclass(dom.HierarchyRequestError, ValueError)


def test_create_element_returns_a_detached_element(document):
    span = document.create_element("SPAN")

    assert isinstance(span, dom.Element)
    assert span.tag_name == "span"
    assert span.parent is None
    assert span.child_nodes == []


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("", id="empty"),
        pytest.param("two words", id="whitespace"),
        pytest.param("tab\tname", id="tab"),
    ],
)
def test_create_element_rejects_invalid_names(document, name):
    with pytest.raises(ValueError, match="invalid element name"):
        document.create_element(name)


def test_create_element_rejects_non_string_names(document):
    with pytest.raises(TypeError, match="element name"):
        document.create_element(1)


def test_create_text_node_returns_a_detached_text(document):
    text = document.create_text_node("hello")

    assert isinstance(text, dom.Text)
    assert text.data == "hello"
    assert text.text_content == "hello"
    assert text.parent is None


def test_create_comment_returns_a_detached_comment(document):
    comment = document.create_comment("note")

    assert isinstance(comment, dom.Comment)
    assert comment.data == "note"
    assert comment.parent is None


def test_insert_before_places_node_before_reference(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    em = document.create_element("em")

    main.insert_before(em, first)

    assert child_tags(main) == ["em", "p", "p", "a"]
    assert em.parent is main


def test_insert_before_without_reference_appends(document):
    main = document.query_selector("#main")
    em = document.create_element("em")

    main.insert_before(em)

    assert child_tags(main) == ["p", "p", "a", "em"]
    assert main.child_nodes[-1] is em


def test_insert_before_moves_node_from_old_parent(document):
    main = document.query_selector("#main")
    link = main.query_selector("a")

    document.body.insert_before(link, main)

    assert link.parent is document.body
    assert link not in main.child_nodes
    assert child_tags(document.body) == ["a", "div"]


def test_insert_before_moves_node_within_the_same_parent(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    link = main.query_selector("a")

    main.insert_before(link, first)

    assert child_tags(main) == ["a", "p", "p"]


def test_insert_before_itself_is_a_no_op(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")

    main.insert_before(first, first)

    assert child_tags(main) == ["p", "p", "a"]
    assert first.parent is main


def test_insert_before_rejects_inserting_a_node_into_itself(document):
    main = document.query_selector("#main")

    with pytest.raises(dom.HierarchyRequestError, match="itself or its descendant"):
        main.insert_before(main)


def test_insert_before_rejects_inserting_an_ancestor_into_a_descendant(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")

    with pytest.raises(dom.HierarchyRequestError, match="itself or its descendant"):
        first.insert_before(main)


def test_insert_before_rejects_a_reference_that_is_not_a_child(document):
    main = document.query_selector("#main")

    with pytest.raises(dom.HierarchyRequestError, match="reference node"):
        main.insert_before(document.create_element("em"), document.body)


def test_insert_before_rejects_a_document_as_a_child(document):
    main = document.query_selector("#main")

    with pytest.raises(dom.HierarchyRequestError, match="Document"):
        main.insert_before(dom.Document())


def test_insert_before_rejects_a_second_document_element(document):
    with pytest.raises(dom.HierarchyRequestError, match="one element"):
        document.insert_before(document.create_element("html"))


def test_insert_before_rejects_a_second_doctype(document):
    with pytest.raises(dom.HierarchyRequestError, match="one doctype"):
        document.insert_before(dom.DocumentType("html"))


def test_insert_before_rejects_a_doctype_in_an_element(document):
    main = document.query_selector("#main")

    with pytest.raises(dom.HierarchyRequestError, match="DocumentType"):
        main.insert_before(dom.DocumentType("html"))


def test_insert_before_rejects_text_in_a_document(document):
    with pytest.raises(dom.HierarchyRequestError, match="Text"):
        document.insert_before(document.create_text_node("x"))


def test_insert_before_allows_comments_in_a_document(document):
    comment = document.create_comment("note")

    document.insert_before(comment, document.document_element)

    assert comment.parent is document
    assert comment.next_sibling is document.document_element


def test_insert_before_allows_moving_the_document_element(document):
    root = document.document_element

    document.insert_before(root)

    assert document.document_element is root
    assert [node for node in document.children] == [root]


def test_replace_child_swaps_the_child_and_returns_the_old_node(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    em = document.create_element("em")

    result = main.replace_child(em, first)

    assert result is first
    assert first.parent is None
    assert em.parent is main
    assert child_tags(main) == ["em", "p", "a"]


def test_replace_child_moves_the_new_node_from_its_old_parent(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    link = main.query_selector("a")

    main.replace_child(link, first)

    assert child_tags(main) == ["a", "p"]
    assert link.parent is main
    assert first.parent is None


def test_replace_child_with_the_same_node_is_a_no_op(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")

    result = main.replace_child(first, first)

    assert result is first
    assert child_tags(main) == ["p", "p", "a"]


def test_replace_child_rejects_an_old_node_that_is_not_a_child(document):
    main = document.query_selector("#main")

    with pytest.raises(dom.HierarchyRequestError, match="not a child"):
        main.replace_child(document.create_element("em"), document.body)


def test_replace_child_rejects_a_new_node_that_is_an_ancestor(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")

    with pytest.raises(dom.HierarchyRequestError, match="itself or its descendant"):
        main.replace_child(main, first)


def test_replace_child_allows_replacing_the_document_element(document):
    old = document.document_element
    new = document.create_element("html")

    result = document.replace_child(new, old)

    assert result is old
    assert old.parent is None
    assert document.document_element is new
    assert new.parent is document


def test_replace_child_rejects_creating_a_second_document_element(document):
    comment = document.create_comment("note")
    document.insert_before(comment, document.document_element)

    with pytest.raises(dom.HierarchyRequestError, match="one element"):
        document.replace_child(document.create_element("html"), comment)


def test_replace_child_allows_replacing_the_doctype(document):
    old = document.doctype
    new = dom.DocumentType("html")

    result = document.replace_child(new, old)

    assert result is old
    assert document.doctype is new


def test_replace_with_swaps_a_node_for_another(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    em = document.create_element("em")

    first.replace_with(em)

    assert first.parent is None
    assert em.parent is main
    assert child_tags(main) == ["em", "p", "a"]


def test_replace_with_multiple_nodes_keeps_their_order(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")

    first.replace_with(document.create_element("em"), document.create_element("strong"))

    assert child_tags(main) == ["em", "strong", "p", "a"]


def test_replace_with_no_nodes_removes_the_node(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")

    first.replace_with()

    assert first.parent is None
    assert child_tags(main) == ["p", "a"]


def test_replace_with_on_a_detached_node_does_nothing(document):
    detached = document.create_element("span")
    replacement = document.create_element("b")

    detached.replace_with(replacement)

    assert detached.parent is None
    assert replacement.parent is None


def test_replace_with_skips_references_that_are_being_moved():
    document = dom.parse("<div><p>1</p><p>2</p><span>3</span></div>")
    div = document.query_selector("div")
    first, second = document.query_selector_all("p")

    first.replace_with(second, document.create_element("em"))

    assert child_tags(div) == ["p", "em", "span"]


def test_replace_with_rejects_inserting_an_ancestor(document):
    first = document.query_selector("#main").query_selector("p")

    with pytest.raises(dom.HierarchyRequestError, match="itself or its descendant"):
        first.replace_with(document.body)


def test_replace_with_rejects_text_in_a_document(document):
    root = document.document_element

    with pytest.raises(dom.HierarchyRequestError, match="Text"):
        root.replace_with(document.create_text_node("x"))


def test_replace_with_rejects_two_document_elements_without_mutating(document):
    root = document.document_element

    with pytest.raises(dom.HierarchyRequestError, match="one element"):
        root.replace_with(
            document.create_element("html"), document.create_element("html")
        )

    assert document.document_element is root
    assert root.parent is document


def test_replace_with_rejects_two_doctypes_without_mutating(document):
    old = document.doctype

    with pytest.raises(dom.HierarchyRequestError, match="one doctype"):
        old.replace_with(dom.DocumentType("html"), dom.DocumentType("html"))

    assert document.doctype is old
    assert old.parent is document


def test_clone_returns_a_different_detached_object(document):
    main = document.query_selector("#main")

    clone = main.clone()

    assert clone is not main
    assert clone.parent is None
    assert clone.tag_name == "div"
    assert clone.child_nodes == []


def test_clone_copies_attributes_independently(document):
    main = document.query_selector("#main")

    clone = main.clone()

    assert dict(clone.attributes) == dict(main.attributes)

    clone.set_attribute("id", "copy")
    assert clone.id == "copy"
    assert main.id == "main"


def test_deep_clone_copies_the_subtree(document):
    main = document.query_selector("#main")

    clone = main.clone(deep=True)

    assert child_tags(clone) == ["p", "p", "a"]
    assert clone.query_selector("a").text_content == "About"
    assert clone.query_selector("a") is not main.query_selector("a")
    assert clone.query_selector("a").parent is clone


def test_deep_clone_preserves_classes(document):
    main = document.query_selector("#main")

    clone = main.clone(deep=True)

    assert clone.class_list == ["container", "wide"]
    assert clone.query_selector("p").class_list == ["intro"]


def test_cloned_class_list_is_independent(document):
    main = document.query_selector("#main")

    clone = main.clone()
    clone.class_list.add("extra")

    assert "extra" in clone.class_list
    assert "extra" not in main.class_list


def test_clone_does_not_copy_computed_style(document):
    main = document.query_selector("#main")
    main.computed_style["color"] = "red"

    clone = main.clone()

    assert clone.computed_style == {}


def test_clone_of_character_data_copies_the_data(document):
    text = document.create_text_node("hello")
    comment = document.create_comment("note")

    text_clone = text.clone()
    comment_clone = comment.clone()

    assert isinstance(text_clone, dom.Text)
    assert text_clone is not text
    assert text_clone.data == "hello"
    assert isinstance(comment_clone, dom.Comment)
    assert comment_clone is not comment
    assert comment_clone.data == "note"


def test_deep_clone_of_an_element_copies_text_and_comments(document):
    element = document.create_element("div")
    element.append(document.create_text_node("hi"))
    element.append(document.create_comment("note"))

    clone = element.clone(deep=True)

    assert [type(node).__name__ for node in clone.child_nodes] == ["Text", "Comment"]
    assert clone.text_content == "hi"


def test_deep_clone_of_a_document_copies_doctype_and_root(document):
    clone = document.clone(deep=True)

    assert isinstance(clone, dom.Document)
    assert clone is not document
    assert clone.doctype is not None
    assert clone.doctype is not document.doctype
    assert clone.document_element is not document.document_element
    assert clone.document_element.tag_name == "html"


def test_shallow_clone_of_a_document_has_no_children(document):
    clone = document.clone()

    assert isinstance(clone, dom.Document)
    assert clone.child_nodes == []


def test_append_rejects_a_doctype_after_the_document_element():
    document = dom.Document()
    root = document.append(document.create_element("html"))

    with pytest.raises(dom.HierarchyRequestError, match="doctype must come before"):
        document.append(dom.DocumentType("html"))

    assert document.child_nodes == [root]
    assert document.doctype is None


def test_insert_before_rejects_an_element_before_the_doctype():
    document = dom.Document()
    doctype = document.append(dom.DocumentType("html"))

    with pytest.raises(dom.HierarchyRequestError, match="doctype must come before"):
        document.insert_before(document.create_element("html"), doctype)

    assert document.child_nodes == [doctype]
    assert document.document_element is None


def test_replace_child_rejects_a_doctype_after_the_document_element():
    document = dom.Document()
    document.append(document.create_element("html"))
    comment = document.append(document.create_comment("note"))

    with pytest.raises(dom.HierarchyRequestError, match="doctype must come before"):
        document.replace_child(dom.DocumentType("html"), comment)

    assert comment.parent is document
    assert document.doctype is None


def test_replace_with_rejects_a_doctype_after_the_document_element():
    document = dom.Document()
    document.append(document.create_element("html"))
    comment = document.append(document.create_comment("note"))

    with pytest.raises(dom.HierarchyRequestError, match="doctype must come before"):
        comment.replace_with(dom.DocumentType("html"))

    assert comment.parent is document
    assert comment.next_sibling is None
    assert document.doctype is None


def test_insert_before_allows_a_doctype_before_the_document_element():
    document = dom.Document()
    root = document.append(document.create_element("html"))
    doctype = dom.DocumentType("html")

    document.insert_before(doctype, root)

    assert document.child_nodes == [doctype, root]
    assert document.doctype is doctype


def test_create_document_fragment_returns_a_detached_empty_fragment(document):
    fragment = document.create_document_fragment()

    assert isinstance(fragment, dom.DocumentFragment)
    assert isinstance(fragment, dom.ParentNode)
    assert fragment.parent is None
    assert fragment.child_nodes == []


def test_append_inserts_a_fragments_children_in_order(document):
    main = document.query_selector("#main")
    fragment = document.create_document_fragment()
    em = document.create_element("em")
    text = document.create_text_node("between")
    strong = document.create_element("strong")
    fragment.append(em)
    fragment.append(text)
    fragment.append(strong)

    result = main.append(fragment)

    assert result is fragment
    assert fragment.parent is None
    assert fragment.child_nodes == []
    assert child_tags(main) == ["p", "p", "a", "em", "strong"]
    assert em.parent is main
    assert text.parent is main
    assert strong.parent is main
    assert main.child_nodes[-2] is text


def test_insert_before_inserts_a_fragments_children_before_the_reference(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    fragment = document.create_document_fragment()
    em = document.create_element("em")
    strong = document.create_element("strong")
    fragment.append(em)
    fragment.append(strong)

    main.insert_before(fragment, first)

    assert child_tags(main) == ["em", "strong", "p", "p", "a"]
    assert fragment.child_nodes == []
    assert em.parent is main
    assert strong.parent is main


def test_replace_child_inserts_a_fragments_children(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    fragment = document.create_document_fragment()
    fragment.append(document.create_element("em"))
    fragment.append(document.create_element("strong"))

    result = main.replace_child(fragment, first)

    assert result is first
    assert first.parent is None
    assert child_tags(main) == ["em", "strong", "p", "a"]
    assert fragment.child_nodes == []


def test_replace_with_inserts_a_fragments_children(document):
    main = document.query_selector("#main")
    first = main.query_selector("p")
    fragment = document.create_document_fragment()
    fragment.append(document.create_element("em"))
    fragment.append(document.create_element("strong"))

    first.replace_with(fragment)

    assert first.parent is None
    assert child_tags(main) == ["em", "strong", "p", "a"]
    assert fragment.child_nodes == []


def test_inserting_a_fragment_with_two_elements_into_a_document_is_rejected(document):
    fragment = document.create_document_fragment()
    first = fragment.append(document.create_element("html"))
    second = fragment.append(document.create_element("html"))

    with pytest.raises(dom.HierarchyRequestError, match="one element"):
        document.append(fragment)

    assert fragment.child_nodes == [first, second]
    assert first.parent is fragment
    assert second.parent is fragment
    assert document.document_element is not first


def test_inserting_a_fragment_with_text_into_a_document_is_rejected(document):
    fragment = document.create_document_fragment()
    text = fragment.append(document.create_text_node("x"))
    body = document.body

    with pytest.raises(dom.HierarchyRequestError, match="Text"):
        document.append(fragment)

    assert fragment.child_nodes == [text]
    assert text.parent is fragment
    assert document.body is body


def test_rejected_fragment_insertion_leaves_the_tree_unchanged():
    document = dom.Document()
    root = document.append(document.create_element("html"))
    fragment = document.create_document_fragment()
    first = fragment.append(document.create_element("p"))
    second = fragment.append(document.create_element("p"))

    with pytest.raises(dom.HierarchyRequestError, match="one element"):
        document.append(fragment)

    assert document.child_nodes == [root]
    assert fragment.child_nodes == [first, second]
    assert first.parent is fragment
    assert second.parent is fragment


def test_deep_clone_of_a_fragment_copies_its_children(document):
    fragment = document.create_document_fragment()
    fragment.append(document.create_element("em"))
    fragment.append(document.create_text_node("x"))

    clone = fragment.clone(deep=True)

    assert isinstance(clone, dom.DocumentFragment)
    assert clone is not fragment
    assert [type(node).__name__ for node in clone.child_nodes] == ["Element", "Text"]
    assert clone.child_nodes[0] is not fragment.child_nodes[0]
    assert clone.child_nodes[0].parent is clone
    assert clone.text_content == "x"


def test_shallow_clone_of_a_fragment_has_no_children(document):
    fragment = document.create_document_fragment()
    fragment.append(document.create_element("em"))

    clone = fragment.clone()

    assert isinstance(clone, dom.DocumentFragment)
    assert clone.child_nodes == []


def test_query_selector_works_on_a_fragment():
    fragment = dom.parse_fragment("<p class='a'>x</p><p>y</p>")

    assert fragment.query_selector("p.a").text_content == "x"
    assert [element.text_content for element in fragment.query_selector_all("p")] == [
        "x",
        "y",
    ]


# Sibling access, which reads a per-node index hint into the parent's
# child_nodes and recovers from a stale hint in one renumbering pass.


def _assert_sibling_accessors(parent):
    """Every child's sibling accessors agree with a plain index lookup."""
    children = parent.child_nodes
    for node in children:
        index = children.index(node)
        assert node.previous_sibling is (children[index - 1] if index else None)
        assert node.next_sibling is (
            children[index + 1] if index + 1 < len(children) else None
        )
        previous_element = next(
            (
                child
                for child in reversed(children[:index])
                if isinstance(child, dom.Element)
            ),
            None,
        )
        next_element = next(
            (
                child
                for child in children[index + 1 :]
                if isinstance(child, dom.Element)
            ),
            None,
        )
        assert node.previous_element_sibling is previous_element
        assert node.next_element_sibling is next_element


def _random_node(document, rng):
    choice = rng.random()
    if choice < 0.3:
        return document.create_text_node("t")
    if choice < 0.4:
        return document.create_comment("c")
    return document.create_element(rng.choice(["div", "span", "p"]))


@pytest.mark.parametrize("seed", range(5))
def test_sibling_accessors_survive_random_mutations(document, seed):
    """Mutations through the public API keep the accessors exact.

    120 rounds per seed, 600 in total, over two parents, with appends,
    insertions, removals, replacements and moves between the parents.
    """
    rng = random.Random(seed)
    first = document.create_element("div")
    second = document.create_element("div")

    for _ in range(120):
        parent = rng.choice([first, second])
        other = second if parent is first else first
        choice = rng.randrange(6)
        if choice == 0:
            parent.append(_random_node(document, rng))
        elif choice == 1 and parent.child_nodes:
            parent.insert_before(
                _random_node(document, rng), rng.choice(parent.child_nodes)
            )
        elif choice == 2 and parent.child_nodes:
            rng.choice(parent.child_nodes).remove()
        elif choice == 3 and parent.child_nodes:
            rng.choice(parent.child_nodes).replace_with(_random_node(document, rng))
        elif choice == 4 and parent.child_nodes:
            parent.replace_child(
                _random_node(document, rng), rng.choice(parent.child_nodes)
            )
        else:
            source = other if other.child_nodes and rng.random() < 0.5 else parent
            if source.child_nodes:
                node = rng.choice(source.child_nodes)
                target = rng.choice([first, second])
                if target.child_nodes and rng.random() < 0.5:
                    target.insert_before(node, rng.choice(target.child_nodes))
                else:
                    target.append(node)
        _assert_sibling_accessors(first)
        _assert_sibling_accessors(second)


def test_sibling_accessors_stay_correct_after_direct_child_list_edits(document):
    """The tree builder edits child_nodes directly; the hint must cope.

    Every mutation below leaves some child's hint stale on purpose, and the
    first accessor read afterwards renumbers the whole list.
    """
    parent = document.create_element("ul")
    first, text, last = (
        document.create_element("li"),
        document.create_text_node("x"),
        document.create_element("li"),
    )
    for node in (first, text, last):
        node.parent = parent
        parent.child_nodes.append(node)
    _assert_sibling_accessors(parent)

    middle = document.create_element("li")
    middle.parent = parent
    parent.child_nodes.insert(1, middle)
    _assert_sibling_accessors(parent)

    del parent.child_nodes[0]
    first.parent = None
    _assert_sibling_accessors(parent)

    # A slice assignment and a clear, as the tree builder's fragment moves do.
    parent.child_nodes[:] = [last, middle, text]
    _assert_sibling_accessors(parent)

    fragment = document.create_document_fragment()
    children = parent.child_nodes
    fragment.child_nodes[:] = children
    for child in children:
        child.parent = fragment
    children.clear()
    _assert_sibling_accessors(parent)
    _assert_sibling_accessors(fragment)
