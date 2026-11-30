from fastenough import dom


def test_from_string_returns_document(loader):
    document = loader.from_string("<p>hello</p>")

    assert isinstance(document, dom.Document)
    assert document.queryselector("body > p").text_content == "hello"


def test_from_string_returns_a_new_document_each_time(loader):
    assert loader.from_string("<p>a</p>") is not loader.from_string("<p>a</p>")
