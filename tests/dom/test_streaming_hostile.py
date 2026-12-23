"""Hostile input for the chunked parser and ``document.write`` (ADR 0033).

Each case runs at two sizes, four apart, and the time may not grow much faster
than the size.
"""

import time

import pytest

from fastenough import dom

pytestmark = pytest.mark.slow

FACTOR = 4
# Linear work is 4 times slower; quadratic work would be 16 times.
BOUND = 9


class Host:
    def __init__(self, scripts):
        self.scripts = scripts
        self.parser = None

    def fetch(self, script):
        script.ready("")

    def execute(self, script):
        callback = self.scripts.get(script.result)
        if callback is not None:
            callback(self.parser.document)


def parsed(html, scripts=(), chunks=None):
    host = Host(dict(scripts))
    parser = dom.Parser(host=host)
    host.parser = parser
    for chunk in chunks or [html]:
        parser.feed(chunk)
    parser.close()
    return parser.document


def assert_linear(run, size):
    def best(n):
        times = []
        for _ in range(3):
            start = time.perf_counter()
            run(n)
            times.append(time.perf_counter() - start)
        return min(times)

    small = best(size // FACTOR)
    large = best(size)
    assert large < small * BOUND, (small, large)


@pytest.mark.parametrize(
    "piece",
    [b"<p>x</p>", b"a", b"<!--aaaaaaaa", b"<a b='cccccccc"],
    ids=["tags", "one-text-node", "comment", "attribute"],
)
def test_one_byte_chunks(piece):
    def run(n):
        data = (piece * (n // len(piece) + 1))[:n]
        parser = dom.Parser()
        for index in range(n):
            parser.feed_bytes(data[index : index + 1])
        parser.close()

    assert_linear(run, 100_000)


def test_one_byte_chunks_behind_a_blocking_script():
    class Waiting:
        def fetch(self, script):
            self.script = script

        def execute(self, script):
            pass

    def run(n):
        host = Waiting()
        parser = dom.Parser(host=host)
        parser.feed("<script src=a></script>")
        for _ in range(n):
            parser.feed("x")
        host.script.ready()
        parser.close()
        assert len(parser.document.query_selector("body").text_content) == n

    assert_linear(run, 100_000)


@pytest.mark.parametrize("piece", ["x", "<", "&", "<p>"], ids=repr)
def test_many_one_character_writes(piece):
    def run(n):
        def script(document):
            for index in range(n):
                document.write(piece[index % len(piece)])

        parsed("<body><script>s</script>", {"s": script})

    assert_linear(run, 10_000)


def test_one_large_write():
    def run(n):
        text = "<p>a&amp;b<br></p>" * (n // 18)
        document = parsed("<body><script>s</script>", {"s": lambda d: d.write(text)})
        assert len(document.query_selector_all("br")) == n // 18

    assert_linear(run, 1_000_000)


@pytest.mark.parametrize("depth", [250, 1000])
def test_writes_that_write_stop_at_the_limit(depth):
    count = [0]

    def script(document):
        count[0] += 1
        if count[0] < depth:
            document.write("<script>s</script>")

    parsed("<script>s</script>", {"s": script})
    assert count[0] == 22


def test_a_thousand_writes_of_a_script_that_writes():
    def run(n):
        def outer(document):
            for _ in range(n):
                document.write("<script>i</script>")

        parsed(
            "<body><script>o</script>",
            {"o": outer, "i": lambda d: d.write("x")},
        )

    assert_linear(run, 4000)


@pytest.mark.parametrize("write", ["", "&", "<!-"], ids=repr)
def test_many_scripts_in_a_long_page(write):
    """The input after each script must not be copied each time."""

    def run(n):
        parsed(
            "<p><script>s</script>" * n + "<p>y</p>" * n,
            {"s": lambda d: d.write(write)},
        )

    assert_linear(run, 8_000)


def test_many_unfinished_writes_before_a_long_rest():
    def run(n):
        html = "<script>s</script>" * 200 + "<br>" * n
        parsed("<body>" + html, {"s": lambda d: d.write("&am")})

    assert_linear(run, 200_000)


def test_many_external_scripts():
    def run(n):
        parsed("<base href=x><p>" + "<script src=a defer></script>" * n)

    assert_linear(run, 8_000)
