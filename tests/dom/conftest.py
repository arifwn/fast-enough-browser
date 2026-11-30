import pytest

from fastenough import dom
from fastenough.dom import DOMLoader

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
def loader():
    return DOMLoader()


@pytest.fixture
def document():
    return dom.parse(SAMPLE_HTML)
