"""Tests for the tokenizer API that the html5lib conformance suite cannot cover."""

import pytest

from fastenough.dom.html import (
    Character,
    Comment,
    Doctype,
    EndTag,
    StartTag,
    State,
    Tokenizer,
)


def tokenize(text, **kwargs):
    return list(Tokenizer(text, **kwargs))


def test_state_can_be_switched_between_tokens():
    tokenizer = Tokenizer("<title>a<b</title>")
    tokens = []
    for token in tokenizer:
        tokens.append(token)
        if isinstance(token, StartTag) and token.name == "title":
            tokenizer.state = State.RCDATA

    assert tokens == [
        StartTag("title", {}),
        Character("a<b"),
        EndTag("title"),
    ]


@pytest.mark.parametrize(
    "state",
    [
        pytest.param(State.DATA, id="data"),
        pytest.param(State.RCDATA, id="rcdata"),
        pytest.param(State.RAWTEXT, id="rawtext"),
        pytest.param(State.SCRIPT_DATA, id="script-data"),
        pytest.param(State.PLAINTEXT, id="plaintext"),
        pytest.param(State.CDATA_SECTION, id="cdata-section"),
    ],
)
def test_content_states_can_be_entered_between_tokens(state):
    tokenizer = Tokenizer("<b>x")

    tokenizer.state = state

    assert tokenizer.state is state


@pytest.mark.parametrize(
    "state",
    [
        pytest.param(State.TAG_NAME, id="tag-name"),
        pytest.param(State.ATTRIBUTE_NAME, id="attribute-name"),
        pytest.param(State.DOCTYPE_NAME, id="doctype-name"),
        pytest.param(State.COMMENT, id="comment"),
        pytest.param(State.CHARACTER_REFERENCE, id="character-reference"),
        pytest.param(State.CDATA_SECTION_BRACKET, id="cdata-section-bracket"),
    ],
)
def test_internal_states_cannot_be_entered_between_tokens(state):
    tokenizer = Tokenizer("<b>x")

    with pytest.raises(ValueError, match="cannot enter the tokenizer"):
        tokenizer.state = state

    assert tokenizer.state is State.DATA


def test_state_rejects_values_that_are_not_states():
    tokenizer = Tokenizer("x")

    with pytest.raises(ValueError, match="cannot enter the tokenizer"):
        tokenizer.state = "DATA"

    assert tokenizer.state is State.DATA


def test_last_start_tag_makes_an_end_tag_appropriate():
    tokenizer = Tokenizer("</title>finished")
    tokenizer.state = State.RCDATA
    tokenizer.last_start_tag = "title"

    assert list(tokenizer) == [EndTag("title"), Character("finished")]


def test_end_tag_is_not_appropriate_without_a_last_start_tag():
    tokenizer = Tokenizer("</title>")
    tokenizer.state = State.RCDATA

    assert list(tokenizer) == [Character("</title>")]


def test_allow_cdata_controls_cdata_sections():
    comment = tokenize("<![CDATA[x]]>")
    tokenizer = Tokenizer("<![CDATA[x]]>")
    tokenizer.allow_cdata = True

    assert comment == [Comment("[CDATA[x]]")]
    assert list(tokenizer) == [Character("x")]


def test_on_error_receives_spec_error_codes():
    codes = []

    tokenize("<a\x00>&bogus;", on_error=codes.append)

    assert codes == [
        "unexpected-null-character",
        "unknown-named-character-reference",
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("a\r\nb", "a\nb", id="crlf"),
        pytest.param("a\rb", "a\nb", id="lone-cr"),
        pytest.param("a\r\r\nb", "a\n\nb", id="repeated-cr"),
    ],
)
def test_newlines_are_normalized(text, expected):
    assert tokenize(text) == [Character(expected)]


def test_attributes_keep_source_order_and_drop_duplicates():
    codes = []

    (tag,) = tokenize('<a href="x" id=y href="ignored" data-z>', on_error=codes.append)

    assert list(tag.attributes.items()) == [
        ("href", "x"),
        ("id", "y"),
        ("data-z", ""),
    ]
    assert codes == ["duplicate-attribute"]


def test_adjacent_character_data_is_merged():
    assert tokenize("a&amp;b") == [Character("a&b")]


def test_self_closing_flag_is_reported():
    (tag,) = tokenize("<br/>")

    assert tag == StartTag("br", {}, self_closing=True)


def test_doctype_identifiers_are_reported():
    (doctype,) = tokenize("<!DOCTYPE html PUBLIC \"public\" 'system'>")

    assert doctype == Doctype("html", "public", "system", force_quirks=False)
    assert tokenize("<!DOCTYPE html>")[0].public_id is None


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("<", id="lone-less-than"),
        pytest.param("</", id="lone-end-tag-open"),
        pytest.param("<!", id="lone-markup-declaration"),
        pytest.param("<!--", id="unfinished-comment"),
        pytest.param("<a", id="unfinished-tag"),
        pytest.param("<a b", id="unfinished-attribute"),
        pytest.param('<a b="', id="unfinished-quoted-value"),
        pytest.param("&", id="lone-ampersand"),
        pytest.param("&#", id="unfinished-numeric-reference"),
        pytest.param("&#x", id="unfinished-hex-reference"),
        pytest.param("&#x110000;", id="out-of-range-reference"),
        pytest.param("\x00", id="null"),
        pytest.param("\ud800", id="lone-surrogate"),
        pytest.param("<?xml?>", id="question-mark"),
        pytest.param("<![CDATA[", id="unfinished-cdata"),
        pytest.param("<!DOCTYPE", id="unfinished-doctype"),
        pytest.param("<script><!--<script>", id="unfinished-script"),
        pytest.param("\r\n\r", id="newlines"),
    ],
)
def test_garbage_never_raises(text):
    list(Tokenizer(text, on_error=lambda code: None))
