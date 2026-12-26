import pytest

from fastenough.utils.words import next_boundary, previous_boundary, word_at

# What Chrome 158 on Linux double clicks.
TEXT = "it's e.g. 3.14 1,000 half-way foo_bar x@y.com (a)  中文 カタカナ a:b"


@pytest.mark.parametrize(
    ("needle", "word"),
    [
        ("it", "it's"),
        ("'", "it's"),
        ("e.g", "e"),
        (".g", "."),
        ("3.14", "3.14"),
        (",000", "1,000"),
        ("half", "half"),
        ("-way", "-"),
        ("_bar", "foo_bar"),
        ("x@", "x"),
        (".com", "."),
        ("(a", "("),
        ("  ", "  "),
        ("中", "中"),
        ("カ", "カタカナ"),
        (":b", ":"),
    ],
)
def test_word_at(needle, word):
    start, end = word_at(TEXT, TEXT.index(needle))
    assert TEXT[start:end] == word


def test_word_at_the_ends():
    assert word_at("", 0) == (0, 0)
    assert word_at("ab", 9) == (0, 2)


def test_boundaries_move_over_words_as_ctrl_and_the_arrows_do():
    text = "alpha beta-gamma, it's  3.14"
    forward, at = [], 0
    while at < len(text):
        at = next_boundary(text, at)
        forward.append(at)
    assert forward == [5, 10, 11, 16, 17, 22, 28]
    back = []
    while at > 0:
        at = previous_boundary(text, at)
        back.append(at)
    assert back == [24, 18, 16, 11, 10, 6, 0]
