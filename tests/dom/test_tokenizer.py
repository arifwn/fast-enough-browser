"""Tests for the tokenizer API that the html5lib conformance suite cannot cover."""

import time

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


def tokenize_with_errors(text, **kwargs):
    errors = []
    tokens = tokenize(text, on_error=errors.append, **kwargs)
    return tokens, errors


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


# Fast paths: runs of ordinary characters. Each test sits on the edge where the
# run has to stop, so it checks that the state machine still sees the special
# character and reports any parse error exactly as the per-character states did.


@pytest.mark.parametrize(
    ("text", "expected_data", "expected_errors"),
    [
        pytest.param(
            "<!-->", "", ["abrupt-closing-of-empty-comment"], id="abrupt-empty"
        ),
        pytest.param(
            "<!--x--!>", "x", ["incorrectly-closed-comment"], id="incorrectly-closed"
        ),
        pytest.param("<!--x--->", "x-", [], id="extra-dash"),
        pytest.param("<!--<!-->", "<!", [], id="nested-marker"),
        pytest.param(
            "<!--a\x00b-->",
            "a\ufffdb",
            ["unexpected-null-character"],
            id="null",
        ),
        pytest.param("<!--a", "a", ["eof-in-comment"], id="eof"),
        pytest.param("<!--", "", ["eof-in-comment"], id="empty-eof"),
    ],
)
def test_comment_run_stops_at_special_characters(text, expected_data, expected_errors):
    tokens, errors = tokenize_with_errors(text)

    assert tokens == [Comment(expected_data)]
    assert errors == expected_errors


def test_long_comment_body_is_assembled_in_one_piece():
    data = "x" * 10_000

    assert tokenize(f"<!--{data}-->") == [Comment(data)]


@pytest.mark.parametrize(
    ("text", "expected_data", "expected_errors"),
    [
        pytest.param(
            '<?xml version="1.0"?>',
            '?xml version="1.0"?',
            ["unexpected-question-mark-instead-of-tag-name"],
            id="processing-instruction-like",
        ),
        pytest.param(
            "<?a\x00b>",
            "?a\ufffdb",
            [
                "unexpected-question-mark-instead-of-tag-name",
                "unexpected-null-character",
            ],
            id="null",
        ),
        pytest.param(
            "<!bogus>", "bogus", ["incorrectly-opened-comment"], id="incorrectly-opened"
        ),
    ],
)
def test_bogus_comment_run_stops_at_special_characters(
    text, expected_data, expected_errors
):
    tokens, errors = tokenize_with_errors(text)

    assert tokens == [Comment(expected_data)]
    assert errors == expected_errors


@pytest.mark.parametrize(
    ("text", "expected_value"),
    [
        pytest.param('<a title="x&amp;y">', "x&y", id="double-quoted"),
        pytest.param("<a title='x&amp;y'>", "x&y", id="single-quoted"),
        pytest.param("<a title=x&amp;y>", "x&y", id="unquoted"),
        pytest.param('<a title="x&amp=">', "x&amp=", id="reference-then-equals"),
        pytest.param('<a title="x&notinx">', "x&notinx", id="reference-then-alnum"),
        pytest.param('<a title="x&notin">', "x&notin", id="legacy-then-quote"),
        pytest.param('<a title="x&notin=1">', "x&notin=1", id="legacy-then-equals"),
        pytest.param('<a title="x&notin;">', "x\u2209", id="named-with-semicolon"),
        pytest.param('<a title="x&">', "x&", id="ampersand-at-end"),
    ],
)
def test_attribute_value_runs_and_references_keep_the_value(text, expected_value):
    (tag,) = tokenize(text)

    assert tag.attributes["title"] == expected_value


def test_long_attribute_value_with_references_is_assembled():
    value = "x&amp;" * 2_000

    (tag,) = tokenize(f'<a title="{value}">')

    assert tag.attributes["title"] == "x&" * 2_000


@pytest.mark.parametrize(
    ("text", "expected_data", "expected_errors"),
    [
        pytest.param("&", "&", [], id="ampersand-at-end-of-input"),
        pytest.param(
            "&amp",
            "&",
            ["missing-semicolon-after-character-reference"],
            id="legacy-name-at-end-of-input",
        ),
        pytest.param(
            "&ampx",
            "&x",
            ["missing-semicolon-after-character-reference"],
            id="legacy-name-then-alnum",
        ),
        pytest.param("&notin;", "\u2209", [], id="named-with-semicolon"),
        pytest.param(
            "&" + "a" * 100 + ";",
            "&" + "a" * 100 + ";",
            ["unknown-named-character-reference"],
            id="longer-than-the-table",
        ),
    ],
)
def test_text_run_handles_references_at_the_end_and_beyond_the_table(
    text, expected_data, expected_errors
):
    tokens, errors = tokenize_with_errors(text)

    assert tokens == [Character(expected_data)]
    assert errors == expected_errors


def test_long_text_run_with_references_is_assembled():
    text = "a &amp; b &copy; c " * 2_000

    assert tokenize(text) == [
        Character(text.replace("&amp;", "&").replace("&copy;", "\u00a9"))
    ]


def test_long_tag_name_run_is_lowercased():
    name = "A" * 5_000

    tokens, errors = tokenize_with_errors(f"<{name}\x00>")

    assert tokens == [StartTag("a" * 5_000 + "\ufffd", {})]
    assert errors == ["unexpected-null-character"]


def test_long_attribute_name_run_is_lowercased():
    name = "A" * 5_000

    tokens, errors = tokenize_with_errors(f"<a {name}\x00=x>")

    assert tokens == [StartTag("a", {"a" * 5_000 + "\ufffd": "x"})]
    assert errors == ["unexpected-null-character"]


def test_rcdata_end_tag_name_run_is_lowercased():
    tokenizer = Tokenizer("</TiTlE>done")
    tokenizer.state = State.RCDATA
    tokenizer.last_start_tag = "title"

    assert list(tokenizer) == [EndTag("title"), Character("done")]


def test_long_inappropriate_end_tag_name_is_flushed_as_text():
    name = "A" * 5_000
    tokenizer = Tokenizer(f"</{name}>")
    tokenizer.state = State.RCDATA
    tokenizer.last_start_tag = "title"

    assert list(tokenizer) == [Character(f"</{name}>")]


@pytest.mark.parametrize(
    ("state", "last_start_tag"),
    [
        pytest.param(State.RCDATA, "title", id="rcdata"),
        pytest.param(State.RAWTEXT, "style", id="rawtext"),
        pytest.param(State.SCRIPT_DATA, "script", id="script-data"),
    ],
)
def test_end_tag_without_gt_is_flushed_as_text(state, last_start_tag):
    tokenizer = Tokenizer("</script")
    tokenizer.state = state
    tokenizer.last_start_tag = last_start_tag

    assert list(tokenizer) == [Character("</script")]


def test_script_data_escaped_run_is_assembled():
    data = "x" * 5_000
    tokenizer = Tokenizer(f"<!--{data}-->")
    tokenizer.state = State.SCRIPT_DATA
    tokenizer.last_start_tag = "script"

    assert list(tokenizer) == [Character(f"<!--{data}-->")]


def test_script_data_escaped_null_is_replaced():
    errors = []
    tokenizer = Tokenizer("<!--a\x00b-->", on_error=errors.append)
    tokenizer.state = State.SCRIPT_DATA
    tokenizer.last_start_tag = "script"

    assert list(tokenizer) == [Character("<!--a\ufffdb-->")]
    assert errors == ["unexpected-null-character"]


def test_script_data_double_escaped_run_is_assembled():
    data = "x" * 5_000
    text = f"<!--<script>{data}</script>-->"
    tokenizer = Tokenizer(text)
    tokenizer.state = State.SCRIPT_DATA
    tokenizer.last_start_tag = "script"

    assert list(tokenizer) == [Character(text)]


def test_cdata_section_run_is_assembled():
    tokenizer = Tokenizer("a\x00b]]>tail")
    tokenizer.state = State.CDATA_SECTION
    tokenizer.allow_cdata = True

    assert list(tokenizer) == [Character("a\x00btail")]


@pytest.mark.parametrize(
    ("text", "expected", "expected_errors"),
    [
        pytest.param(
            "<!DOCTYPE HTML>",
            [Doctype("html", None, None, False)],
            [],
            id="name",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "p" "s">',
            [Doctype("html", "p", "s", False)],
            [],
            id="public-and-system",
        ),
        pytest.param(
            "<!DOCTYPE html PUBLIC>",
            [Doctype("html", None, None, True)],
            ["missing-doctype-public-identifier"],
            id="missing-public-identifier",
        ),
        pytest.param(
            '<!DOCTYPE html SYSTEM "s>">',
            [Doctype("html", None, "s", True), Character('">')],
            ["abrupt-doctype-system-identifier"],
            id="abrupt-system-identifier",
        ),
        pytest.param(
            '<!DOCTYPE html PUBLIC "p',
            [Doctype("html", "p", None, True)],
            ["eof-in-doctype"],
            id="eof-in-public-identifier",
        ),
        pytest.param(
            "<!DOCTYPE h\x00tml>",
            [Doctype("h\ufffdtml", None, None, False)],
            ["unexpected-null-character"],
            id="null-in-name",
        ),
    ],
)
def test_doctype_identifier_runs(text, expected, expected_errors):
    tokens, errors = tokenize_with_errors(text)

    assert tokens == expected
    assert errors == expected_errors


def test_long_doctype_identifier_runs_are_assembled():
    name = "H" * 2_000
    public_id = "p" * 2_000
    system_id = "s" * 2_000

    tokens = tokenize(f'<!DOCTYPE {name} PUBLIC "{public_id}" "{system_id}">')

    assert tokens == [Doctype("h" * 2_000, public_id, system_id, False)]


def test_newlines_inside_comment_and_attribute_runs_are_normalized():
    tokens, errors = tokenize_with_errors('<!--a\r\nb\rc--><a title="x\r\ny">')

    assert tokens == [Comment("a\nb\nc"), StartTag("a", {"title": "x\ny"})]
    assert errors == []


# Scaling: tokenizing 4x the input must take roughly 4x as long. Quadratic
# growth would be roughly 16x, so a bound of 8 leaves room for timer noise.


def _repeat_to(unit, size):
    return (unit * (size // len(unit) + 1))[:size]


def _long_comment(size):
    return "<!--" + "x" * size + "-->"


def _text_with_references(size):
    return "<p>" + _repeat_to("a &amp; b &copy; c ", size - 7)


def _attribute_with_references(size):
    return '<a title="' + _repeat_to("x&amp;", size - 12) + '">'


def _text_with_lone_less_than(size):
    return _repeat_to("x<x<", size)


def _script_with_special_characters(size):
    return _repeat_to("if (a < b && c) { s += 'a<b'; }\n", size)


def _drain_tokenizer(text, state=None, last_start_tag=None):
    tokenizer = Tokenizer(text)
    if state is not None:
        tokenizer.state = state
        tokenizer.last_start_tag = last_start_tag
    for _ in tokenizer:
        pass


def _best_tokenize_time(text, state=None, last_start_tag=None, runs=3):
    best = None
    for _ in range(runs):
        start = time.perf_counter()
        _drain_tokenizer(text, state, last_start_tag)
        elapsed = time.perf_counter() - start
        if best is None or elapsed < best:
            best = elapsed
    return best


@pytest.mark.slow
@pytest.mark.parametrize(
    ("build", "size", "state", "last_start_tag"),
    [
        pytest.param(_long_comment, 100_000, None, None, id="long-comment"),
        pytest.param(_text_with_references, 100_000, None, None, id="text-references"),
        pytest.param(
            _attribute_with_references, 100_000, None, None, id="attribute-references"
        ),
        pytest.param(
            _text_with_lone_less_than, 100_000, None, None, id="lone-less-than"
        ),
        pytest.param(
            _script_with_special_characters,
            100_000,
            State.SCRIPT_DATA,
            "script",
            id="script-data",
        ),
    ],
)
def test_tokenizing_time_grows_linearly(build, size, state, last_start_tag):
    small = build(size)
    large = build(size * 4)

    small_time = _best_tokenize_time(small, state, last_start_tag)
    large_time = _best_tokenize_time(large, state, last_start_tag)

    assert large_time < small_time * 8, (
        f"tokenizing 4x the input took {large_time / small_time:.1f}x as long"
    )
