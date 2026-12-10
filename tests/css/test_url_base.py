"""url() values remember the base URL of the sheet that declared them."""

from fastenough import dom
from fastenough.css import StyleResolver, document_stylesheets, parse_stylesheet, values
from fastenough.css import serialize as css_serialize


def longhand(sheet, name):
    rule = sheet.rules[0]
    return next(d.value for d in rule.longhands if d.name == name)


def test_sheet_url_is_recorded():
    sheet = parse_stylesheet(
        "p { background: url(a.png), url('b.png') }", base_url="http://h/css/s.css"
    )
    assert longhand(sheet, "background-image") == (
        values.URL("a.png", "http://h/css/s.css"),
        values.URL("b.png", "http://h/css/s.css"),
    )


def test_no_base_without_sheet_url():
    sheet = parse_stylesheet("p { list-style-image: url(a.png) }")
    assert longhand(sheet, "list-style-image") == values.URL("a.png")


def test_nested_and_imported_rules_use_their_own_sheet():
    def loader(url):
        return (
            "q { background-image: url(c.png) }" if url.endswith("sub/i.css") else None
        )

    sheet = parse_stylesheet(
        "@import 'sub/i.css'; p { & span { background-image: url(n.png) } }",
        base_url="http://h/s.css",
        loader=loader,
    )
    nested = sheet.rules[1].rules[0]
    assert nested.longhands[0].value == (values.URL("n.png", "http://h/s.css"),)
    imported = sheet.rules[0].stylesheet.rules[0]
    assert imported.longhands[0].value == (values.URL("c.png", "http://h/sub/i.css"),)


def test_inline_style_has_no_base_and_link_sheet_has_its_own():
    document = dom.parse(
        '<link rel=stylesheet href="css/a.css"><body style="background-image:url(i.png)">'
        "<p>x"
    )
    resolver = StyleResolver(
        author=document_stylesheets(
            document,
            url="http://h/dir/page.html",
            loader=lambda url: "p { background-image: url(../img/b.png) }",
        )
    )
    body = resolver.computed_style(document.query_selector("body"))
    p = resolver.computed_style(document.query_selector("p"))
    assert body["background-image"] == (values.URL("i.png"),)
    assert p["background-image"] == (
        values.URL("../img/b.png", "http://h/dir/css/a.css"),
    )


def test_serialization_writes_the_url_as_written():
    sheet = parse_stylesheet(
        "p { background-image: url(a.png) }", base_url="http://h/css/s.css"
    )
    assert css_serialize.serialize_stylesheet(sheet) == (
        'p { background-image: url("a.png"); }'
    )
