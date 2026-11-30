import pytest

from fastenough import dom


def test_class_list_reads_tokens_in_attribute_order(document):
    main = document.query_selector("#main")

    assert list(main.class_list) == ["container", "wide"]
    assert len(main.class_list) == 2
    assert "wide" in main.class_list
    assert "missing" not in main.class_list


def test_class_list_is_empty_without_a_class_attribute(document):
    link = document.query_selector("a")

    assert len(link.class_list) == 0
    assert list(link.class_list) == []
    assert "anything" not in link.class_list


def test_class_list_is_a_live_view(document):
    link = document.query_selector("a")

    link.set_attribute("class", "one two")
    assert list(link.class_list) == ["one", "two"]

    link.set_attribute("class", "three")
    assert list(link.class_list) == ["three"]

    link.remove_attribute("class")
    assert list(link.class_list) == []


def test_class_list_returns_the_same_view_each_time(document):
    link = document.query_selector("a")

    assert link.class_list is link.class_list


def test_class_list_drops_duplicate_tokens(document):
    link = document.query_selector("a")
    link.set_attribute("class", "a a b a")

    assert list(link.class_list) == ["a", "b"]
    assert len(link.class_list) == 2


def test_class_list_add_writes_the_class_attribute(document):
    link = document.query_selector("a")

    link.class_list.add("nav")

    assert link.get_attribute("class") == "nav"


def test_class_list_add_preserves_order_and_ignores_existing_tokens(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one two")

    link.class_list.add("three", "one")

    assert link.get_attribute("class") == "one two three"


def test_class_list_remove_writes_the_class_attribute(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one two three")

    link.class_list.remove("two")

    assert link.get_attribute("class") == "one three"


def test_class_list_remove_ignores_unknown_tokens(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one")

    link.class_list.remove("missing")

    assert link.get_attribute("class") == "one"


def test_class_list_toggle(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one")

    assert link.class_list.toggle("two") is True
    assert link.get_attribute("class") == "one two"

    assert link.class_list.toggle("two") is False
    assert link.get_attribute("class") == "one"


def test_class_list_toggle_with_force(document):
    link = document.query_selector("a")

    assert link.class_list.toggle("one", True) is True
    assert "one" in link.class_list

    assert link.class_list.toggle("one", False) is False
    assert "one" not in link.class_list


def test_class_list_replace(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one two")

    assert link.class_list.replace("one", "three") is True
    assert link.get_attribute("class") == "three two"


def test_class_list_replace_returns_false_for_an_absent_token(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one")

    assert link.class_list.replace("missing", "two") is False
    assert link.get_attribute("class") == "one"


def test_class_list_replace_does_not_duplicate_the_new_token(document):
    link = document.query_selector("a")
    link.set_attribute("class", "one two")

    link.class_list.replace("one", "two")

    assert link.get_attribute("class") == "two"


@pytest.mark.parametrize(
    ("token", "message"),
    [
        pytest.param("", "empty", id="empty"),
        pytest.param("two words", "whitespace", id="whitespace"),
        pytest.param("tab\tseparated", "whitespace", id="tab"),
    ],
)
def test_class_list_rejects_invalid_tokens(document, token, message):
    link = document.query_selector("a")

    with pytest.raises(ValueError, match=message):
        link.class_list.add(token)


def test_class_list_rejects_non_string_tokens(document):
    link = document.query_selector("a")

    with pytest.raises(TypeError, match="strings"):
        link.class_list.add(1)


def test_class_list_changes_affect_selector_matching(document):
    link = document.query_selector("a")

    link.class_list.add("nav")

    assert document.query_selector(".nav") is link
    assert isinstance(link.class_list, dom.ClassList)


def test_class_list_compares_with_lists_and_sets(document):
    main = document.query_selector("#main")

    assert main.class_list == ["container", "wide"]
    assert main.class_list == ("container", "wide")
    assert main.class_list == {"container", "wide"}
