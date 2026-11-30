import pytest

from fastenough.dom.loader import DOMLoader

SAMPLE_HTML = """\
<!DOCTYPE html>
<html>
  <head><title>Sample</title></head>
  <body>
    <div id="main" class="container">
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
def document(loader):
    return loader.from_string(SAMPLE_HTML)
