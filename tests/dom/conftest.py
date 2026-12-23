import pytest

from fastenough import dom

SAMPLE_HTML = """\
<!DOCTYPE html>
<html>
  <head><title>Sample</title></head>
  <body>
    <div id="main" class="container wide">
      <p class="intro">First</p>
      <p>Second</p>
      <a href="/about">About</a>
    </div>
  </body>
</html>
"""


@pytest.fixture
def document():
    return dom.parse(SAMPLE_HTML)


class ScriptTestHost:
    """A :class:`fastenough.dom.ScriptHost` that runs Python callables.

    ``scripts`` maps the source of a script (the text of an inline one, the
    result for an external one) to what runs in its place; other scripts do
    nothing. ``files`` maps a URL to the source loaded for it. With
    ``hold=True`` the external scripts stay unloaded until ``load``.
    """

    def __init__(self, scripts=None, files=None, *, hold=False):
        self.scripts = scripts or {}
        self.files = files or {}
        self.hold = hold
        self.fetched = []
        self.ran = []
        self.parser = None

    def fetch(self, script):
        self.fetched.append(script)
        if not self.hold:
            self.load(script)

    def load(self, script):
        url = script.url
        if url is None:
            script.ready()
        elif url in self.files:
            script.ready(self.files[url])
        else:
            script.fail()

    def execute(self, script):
        self.ran.append(script.result)
        callback = self.scripts.get(script.result)
        if callback is not None:
            callback(self.parser.document)


@pytest.fixture
def script_host():
    return ScriptTestHost


@pytest.fixture
def run_scripted():
    """Parse ``html`` with a test host; returns the parser and the host."""

    def run(html, scripts=None, files=None, *, chunks=None, **options):
        host = ScriptTestHost(scripts, files)
        parser = dom.Parser(host=host, **options)
        host.parser = parser
        for chunk in chunks or [html]:
            parser.feed(chunk)
        parser.close()
        return parser, host

    return run
