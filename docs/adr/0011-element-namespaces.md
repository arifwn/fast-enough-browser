# 0011. Element namespaces

- Status: Accepted
- Date: 2026-12-02

## Context

Foreign content (roadmap step 6e) parses `svg` and `math` subtrees into elements that are not HTML. SVG and MathML have their own namespace URIs, and attributes such as `xlink:href`, `xml:lang` and `xmlns:xlink` belong to attribute namespaces. The tree has to carry that information before the tree builder can create foreign elements.

Today `Element` lowercases every element and attribute name and has no namespace slot, `Document.create_element` only creates HTML elements, and `tag_name` is always the lowercase local name. The CSS selector engine matches elements through a cross-module protocol (see `docs/modules/css.md`), and ADR 0003 forbids `css` from importing `dom`, so the protocol has to say how a namespace is exposed without creating a dependency.

## Decision

1. **Namespace constants.** A new `src/fastenough/dom/namespaces.py` holds the six Infra namespace URIs: `HTML_NAMESPACE`, `SVG_NAMESPACE`, `MATHML_NAMESPACE`, `XLINK_NAMESPACE`, `XML_NAMESPACE` and `XMLNS_NAMESPACE`. `fastenough.dom` exports all six.

2. **Elements.** `Element` gets a `namespace_uri` slot, set in `__init__` and named after the DOM's `namespaceURI`. The constructor is `Element(local_name, attributes=None, namespace_uri=HTML_NAMESPACE)`. Only HTML-namespace elements lowercase their local name; SVG and MathML elements keep the case they are given, so a local name can be `foreignObject` or `clipPath`. `tag_name` stays the lowercase local name for HTML elements (the existing, documented choice) and is the local name unchanged for other namespaces; parsed elements have no prefix. `TemplateElement` is only created for `template` in the HTML namespace, so the `_create_element` factory in `nodes.py` takes a `namespace_uri` too.

3. **`Document.create_element_ns(namespace_uri, qualified_name)`.** It creates a detached element in the given namespace. `create_element(name)` keeps creating HTML elements, as before. A qualified name with a prefix is rejected with `ValueError` for now: the parser never creates prefixed qualified names, because it stores the namespace and the local name separately, and prefix support can be added with the tree builder's foreign content rules if a use appears.

4. **Attributes.** `attributes` stays a read-only mapping keyed by qualified name, so the keys are `viewBox`, `xlink:href` and the like. `get_attribute`, `set_attribute`, `has_attribute` and `remove_attribute` lowercase the name only on HTML-namespace elements, and the constructor lowercases attribute names only for HTML elements. Attributes created with a namespace (the parser will create them in 6e-2 for `xlink:*`, `xml:*` and `xmlns*` on foreign elements) keep their namespace URI in a per-element dict that is `None` until first used, so ordinary elements pay no memory for it. The public API is:
   - `set_attribute_ns(namespace_uri, qualified_name, value)`,
   - `get_attribute_ns(namespace_uri, local_name)`,
   - `attribute_namespace_uri(qualified_name)`, returning the namespace URI or `None`.

   Removing or overwriting an attribute through the non-namespaced methods keeps the namespace dict consistent: `set_attribute` and `remove_attribute` drop any namespace recorded for the qualified name, and `set_attribute_ns` with a falsy namespace does the same. Attributes are identified by qualified name rather than by the DOM's namespace plus local name, which is enough because the parser only produces canonical prefixes.

5. **The CSS element protocol.** The protocol gains an optional `namespace_uri` property. When it is absent, or equals the HTML namespace URI, the element is treated as HTML. `css.selectors` must not import `dom`, so it defines its own copy of the HTML namespace URI string. Type selectors and attribute selector names match ASCII case-insensitively against HTML elements and case-sensitively against everything else: `svg foreignObject` matches an SVG element whose local name is `foreignObject`, and `foreignobject` does not. The selector parser keeps the original case of type and attribute names next to the lowercased form. Namespace prefixes in selectors (`svg|rect`, `*|*`) stay unsupported and raise `SelectorError`. The `:nth-of-type` family also compares the namespace, so elements with the same local name but different namespaces are not the same type. The protocol docstring at the top of `selectors.py` and the "Element protocol" section of `docs/modules/css.md` describe this; the sketched `namespace` property there is renamed to `namespace_uri`.

6. **Serialization.** The void-element, raw-text and template-contents checks apply only to HTML-namespace elements, so a foreign element named `br` or `script` serializes normally. Tag names are written as stored, so foreign element case is preserved. An attribute's serialized name is its qualified name, which is what the parser stores and what the spec's rule for an attribute's serialized name produces for `xml:lang`, `xmlns:xlink` and `xlink:href`.

7. **The conformance dump.** `tests/dom/conformance/suite.py` prints trees the way html5lib-tests expects: `<svg svg>` for an SVG element named `svg`, `<math mi>` for MathML, plain `<div>` for HTML. Namespaced attributes print as `xlink href="..."`, `xml lang="..."` and `xmlns xlink="..."`. Attribute lines are sorted by their printed text. Foreign fragment contexts (`svg path`) stay unsupported in this task.

The parser's behaviour does not change in this task: every parsed element is still created in the HTML namespace, so the conformance counts stay the same until 6e-2.

## Consequences

- The tree model can represent SVG and MathML elements and namespaced attributes before the tree builder learns to create them. Step 6e-2 only has to add the parser rules and pass a namespace through `_create_element`.
- Foreign names keep their case in `local_name` and `tag_name`, while HTML names stay lowercased. Callers that assumed every name is lowercase must check the namespace, and the CSS engine now does.
- The namespace URI for the HTML namespace is written twice, once in `dom.namespaces` and once in `css.selectors`, because of the dependency rule. A test asserts that `css` does not import `dom`; the duplicated string is the price of keeping the protocol a protocol.
- The per-element attribute namespace dict costs one slot and one `None` store per element, and no dict allocation until a namespaced attribute appears.
- Prefixes are not supported for elements created through `create_element_ns`, and not for selectors. Both can be added later without changing the stored model, because the namespace and the local name are already separate.
- A `template` in a foreign namespace is an ordinary `Element`, not a `TemplateElement`. The tree builder only creates templates for the HTML namespace, so template contents and template insertion modes remain an HTML concept.
